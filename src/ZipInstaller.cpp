#include "ZipInstaller.h"

#include "JsonStd.h"
#include "PortableFs.h"
#include "miniz.h"

#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QUuid>

#include "QtCompat.h"

namespace {

// Windows device names are reserved in every directory and with any
// extension: "CON", "nul.txt" and "Com1.json" all open the device, not a
// file. Matched case-insensitively against the part before the first dot.
bool isWindowsReservedName(const QString &segment)
{
	QString base = segment.section(QLatin1Char('.'), 0, 0).toUpper();
	while (base.endsWith(QLatin1Char(' ')))
		base.chop(1);  // "NUL .txt" is still NUL

	static const char *const fixedNames[] = { "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$" };
	for (const char *name : fixedNames) {
		if (base == QLatin1String(name))
			return true;
	}
	// COM0-9 / LPT0-9, plus the superscript digits Windows also maps to ports.
	if (base.size() == 4 && (base.startsWith(QLatin1String("COM")) || base.startsWith(QLatin1String("LPT")))) {
		const QChar d = base.at(3);
		if ((d >= QLatin1Char('0') && d <= QLatin1Char('9'))
			|| d == QChar(0x00B9) || d == QChar(0x00B2) || d == QChar(0x00B3))
			return true;
	}
	return false;
}

// One path segment of a zip entry name (daz-script-server-yau7.4.4).
bool isSafePathSegment(const QString &segment)
{
	if (segment == QLatin1String("."))
		return true;  // "./manifest.json" is harmless
	if (segment == QLatin1String(".."))
		return false;
	// Win32 strips trailing dots and spaces, so ".. " opens "..", and
	// "a." and "a" are the same file.
	if (segment.endsWith(QLatin1Char('.')) || segment.endsWith(QLatin1Char(' ')))
		return false;
	for (const QChar c : segment) {
		// ':' names an NTFS alternate data stream ("foo:bar") or a drive;
		// the rest are invalid in Windows file names.
		if (c.unicode() < 0x20 || c == QLatin1Char(':') || c == QLatin1Char('<') || c == QLatin1Char('>')
			|| c == QLatin1Char('"') || c == QLatin1Char('|') || c == QLatin1Char('?') || c == QLatin1Char('*'))
			return false;
	}
	return !isWindowsReservedName(segment);
}

// Zip entries always use forward slashes per the zip spec, but a malicious
// entry could smuggle a backslash to escape on Windows -- treat both as path
// separators when validating.
bool isSafeRelativePath(const QString &entryName)
{
	if (entryName.isEmpty())
		return false;

	// Absolute paths: leading slash, or a Windows drive letter (e.g. "C:\...").
	if (entryName.startsWith('/') || entryName.startsWith('\\'))
		return false;
	if (entryName.size() >= 2 && entryName.at(1) == ':')
		return false;

	QString normalized = entryName;
	normalized.replace(QLatin1Char('\\'), QLatin1Char('/'));
	const QStringList segments = normalized.split(QLatin1Char('/'), QtCompat::SkipEmptyParts);
	for (const QString &segment : segments) {
		if (!isSafePathSegment(segment))
			return false;
	}
	return true;
}

// Unix symlink detection: when an entry was written by a Unix zip tool, the
// upper 16 bits of m_external_attr hold the st_mode value, whose file-type
// nibble (S_IFMT) is S_IFLNK (0xA000) for a symlink.
bool isSymlinkEntry(const mz_zip_archive_file_stat &stat)
{
	const mz_uint32 unixMode = stat.m_external_attr >> 16;
	return (unixMode & 0xF000) == 0xA000;
}

// Threaded through mz_zip_reader_extract_to_callback: writes decompressed
// bytes to destFile while independently re-counting them against the caps,
// so a header that under-reports an entry's real size cannot smuggle a
// zip bomb past the earlier header-based pre-check.
struct LiveExtractContext {
	QFile   *destFile        = nullptr;
	qint64   entryBytesSoFar = 0;
	qint64  *totalBytesSoFar = nullptr;  // shared running total across the whole archive
	qint64   entryLimit      = 0;
	qint64   totalLimit      = 0;
	bool     limitExceeded   = false;
};

size_t liveExtractWriteCallback(void *pOpaque, mz_uint64 /*fileOfs*/, const void *pBuf, size_t n)
{
	auto *ctx = static_cast<LiveExtractContext *>(pOpaque);

	ctx->entryBytesSoFar += static_cast<qint64>(n);
	*ctx->totalBytesSoFar += static_cast<qint64>(n);
	if (ctx->entryBytesSoFar > ctx->entryLimit || *ctx->totalBytesSoFar > ctx->totalLimit) {
		ctx->limitExceeded = true;
		return 0;  // any return value != n aborts extraction immediately
	}

	const qint64 written = ctx->destFile->write(static_cast<const char *>(pBuf), static_cast<qint64>(n));
	if (written != static_cast<qint64>(n)) {
		ctx->limitExceeded = false;  // not a limit failure, but still must abort
		return 0;
	}
	return n;
}

// RAII guard so every early-return path below still calls mz_zip_reader_end().
class ZipReaderGuard {
public:
	explicit ZipReaderGuard(mz_zip_archive *zip) : m_zip(zip) {}
	~ZipReaderGuard() { mz_zip_reader_end(m_zip); }
	ZipReaderGuard(const ZipReaderGuard &) = delete;
	ZipReaderGuard &operator=(const ZipReaderGuard &) = delete;

private:
	mz_zip_archive *m_zip;
};

QString newUuidNoBraces() {
	return QtCompat::uuidWithoutBraces();
}

}  // namespace

ZipInstaller::ZipInstaller(QString packagesDir)
	: ZipInstaller(std::move(packagesDir), Limits())
{
}

ZipInstaller::ZipInstaller(QString packagesDir, Limits limits)
	: m_packagesDir(std::move(packagesDir))
	, m_limits(limits)
{
}

ZipInstaller::StageResult ZipInstaller::extractToStaging(const QString &zipPath) const
{
	StageResult result;

	if (!QFileInfo(zipPath).exists()) {
		result.errorMessage = QString::fromLatin1("Archive not found: %1").arg(zipPath);
		return result;
	}

	QDir packagesDir(m_packagesDir);
	if (!packagesDir.mkpath(QString::fromLatin1("."))) {
		result.errorMessage = QString::fromLatin1("Could not create packages directory: %1").arg(m_packagesDir);
		return result;
	}

	const QString stagingRoot = packagesDir.filePath(QString::fromLatin1(".staging/") + newUuidNoBraces());
	QDir stagingDir(stagingRoot);
	if (!stagingDir.mkpath(QString::fromLatin1("."))) {
		result.errorMessage = QString::fromLatin1("Could not create staging directory: %1").arg(stagingRoot);
		return result;
	}

	auto failAndCleanStaging = [&](const QString &message) -> StageResult {
		PortableFs::removeRecursively(stagingRoot);
		result.success = false;
		result.errorMessage = message;
		return result;
	};

	mz_zip_archive zip;
	memset(&zip, 0, sizeof(zip));
	if (!mz_zip_reader_init_file(&zip, zipPath.toUtf8().constData(), 0)) {
		return failAndCleanStaging(QString::fromLatin1("Not a valid zip archive: %1").arg(zipPath));
	}
	ZipReaderGuard zipGuard(&zip);

	const mz_uint numFiles = mz_zip_reader_get_num_files(&zip);
	// Compare in 64-bit: a zip64 count above INT_MAX would wrap negative as int.
	if (static_cast<qint64>(numFiles) > static_cast<qint64>(m_limits.maxEntryCount)) {
		return failAndCleanStaging(QString::fromLatin1("Archive has too many entries (%1 > %2)")
			.arg(numFiles).arg(m_limits.maxEntryCount));
	}

	qint64 liveTotalBytes = 0;

	for (mz_uint i = 0; i < numFiles; ++i) {
		mz_zip_archive_file_stat stat;
		if (!mz_zip_reader_file_stat(&zip, i, &stat)) {
			return failAndCleanStaging(QString::fromLatin1("Could not read archive entry %1").arg(i));
		}

		if (stat.m_is_encrypted) {
			return failAndCleanStaging(QString::fromLatin1("Encrypted entries are not allowed: %1")
				.arg(QString::fromUtf8(stat.m_filename)));
		}
		if (!stat.m_is_supported) {
			return failAndCleanStaging(QString::fromLatin1("Unsupported compression method for entry: %1")
				.arg(QString::fromUtf8(stat.m_filename)));
		}

		const QString entryName = QString::fromUtf8(stat.m_filename);
		if (!isSafeRelativePath(entryName)) {
			return failAndCleanStaging(QString::fromLatin1("Archive entry has an unsafe path: %1").arg(entryName));
		}
		if (isSymlinkEntry(stat)) {
			return failAndCleanStaging(QString::fromLatin1("Symlink entries are not allowed: %1").arg(entryName));
		}

		// Header-based pre-check: cheap, but a crafted header can lie -- the
		// real enforcement is the live recount in liveExtractWriteCallback below.
		if (stat.m_uncomp_size > static_cast<mz_uint64>(m_limits.maxEntryUncompressedBytes)) {
			return failAndCleanStaging(QString::fromLatin1("Archive entry exceeds the per-entry size limit: %1").arg(entryName));
		}
		if (stat.m_uncomp_size > 0 && stat.m_comp_size == 0) {
			return failAndCleanStaging(QString::fromLatin1("Archive entry has an implausible size (possible zip bomb): %1").arg(entryName));
		}
		if (stat.m_comp_size > 0) {
			const qint64 ratio = static_cast<qint64>(stat.m_uncomp_size / stat.m_comp_size);
			if (ratio > m_limits.maxCompressionRatio) {
				return failAndCleanStaging(QString::fromLatin1("Archive entry's compression ratio is implausible (possible zip bomb): %1").arg(entryName));
			}
		}

		if (stat.m_is_directory) {
			if (!stagingDir.mkpath(entryName)) {
				return failAndCleanStaging(QString::fromLatin1("Could not create directory for entry: %1").arg(entryName));
			}
			continue;
		}

		const QString destPath = stagingDir.filePath(entryName);
		const QFileInfo destInfo(destPath);
		if (!QDir().mkpath(destInfo.absolutePath())) {
			return failAndCleanStaging(QString::fromLatin1("Could not create parent directory for entry: %1").arg(entryName));
		}

		QFile destFile(destPath);
		if (!destFile.open(QIODevice::WriteOnly)) {
			return failAndCleanStaging(QString::fromLatin1("Could not write extracted entry: %1").arg(entryName));
		}

		LiveExtractContext ctx;
		ctx.destFile = &destFile;
		ctx.totalBytesSoFar = &liveTotalBytes;
		ctx.entryLimit = m_limits.maxEntryUncompressedBytes;
		ctx.totalLimit = m_limits.maxTotalUncompressedBytes;

		const mz_bool extractOk = mz_zip_reader_extract_to_callback(&zip, i, liveExtractWriteCallback, &ctx, 0);
		// close() returns void; a flush failure (e.g. full disk) only shows
		// up in flush()'s result and error().
		const bool flushed = destFile.flush();
		destFile.close();

		if (!extractOk) {
			if (ctx.limitExceeded) {
				return failAndCleanStaging(QString::fromLatin1("Archive exceeded size limits during extraction (zip bomb defense): %1").arg(entryName));
			}
			return failAndCleanStaging(QString::fromLatin1("Failed to extract archive entry: %1").arg(entryName));
		}
		if (!flushed || destFile.error() != QFile::NoError) {
			return failAndCleanStaging(QString::fromLatin1("Could not finish writing extracted entry %1: %2")
				.arg(entryName, destFile.errorString()));
		}
	}

	// manifest.json is required at the extracted root and must name the
	// package id this install will land under.
	const QString manifestPath = stagingDir.filePath(QString::fromLatin1("manifest.json"));
	QFile manifestFile(manifestPath);
	if (!manifestFile.open(QIODevice::ReadOnly)) {
		return failAndCleanStaging(QString::fromLatin1("Archive is missing manifest.json at its root"));
	}
	const QByteArray manifestBytes = manifestFile.readAll();
	manifestFile.close();

	QVariantMap manifest;
	std::string parseError;
	if (!JsonStd::parseObject(manifestBytes, manifest, parseError)) {
		return failAndCleanStaging(QString::fromLatin1("manifest.json is not valid JSON: %1").arg(QString::fromStdString(parseError)));
	}

	const QString packageId = manifest.value(QString::fromLatin1("id")).toString();
	static const QtCompat::WholeMatch idPattern(QString::fromLatin1("[A-Za-z0-9_-]+"));
	const bool idMatches = idPattern.matches(packageId);
	if (packageId.isEmpty() || !idMatches) {
		return failAndCleanStaging(QString::fromLatin1("manifest.json 'id' field must be a non-empty string matching [A-Za-z0-9_-]+"));
	}

	result.success = true;
	result.packageId = packageId;
	result.version = manifest.value(QString::fromLatin1("version")).toString();
	result.stagingDir = stagingRoot;
	return result;
}

ZipInstaller::CommitResult ZipInstaller::commit(const QString &packageId, const QString &stagingDir) const
{
	CommitResult result;
	QDir packagesDir(m_packagesDir);
	const QString finalDir = packagesDir.filePath(packageId);

	if (QFileInfo(finalDir).exists()) {
		// Overwrite-by-id: move the existing install aside and swap the staged
		// one into place. The displaced one is kept (result.previousPackageDir)
		// until the caller has prepared the new install's environment, so a
		// failure on either leg, or later, leaves a recognizable
		// `.old-<uuid>` directory rather than a half-replaced or lost package.
		const QString displacedDir = packagesDir.filePath(
			packageId + QString::fromLatin1(".old-") + newUuidNoBraces());
		if (!QDir().rename(finalDir, displacedDir)) {
			result.errorMessage = QString::fromLatin1(
				"Could not move aside the existing package to replace it: %1").arg(finalDir);
			return result;
		}
		if (!QDir().rename(stagingDir, finalDir)) {
			QDir().rename(displacedDir, finalDir);  // best-effort restore of the previous install
			result.errorMessage = QString::fromLatin1("Could not move staged package into place: %1").arg(finalDir);
			return result;
		}
		result.previousPackageDir = displacedDir;
	} else if (!QDir().rename(stagingDir, finalDir)) {
		result.errorMessage = QString::fromLatin1("Could not move staged package into place: %1").arg(finalDir);
		return result;
	}

	result.success = true;
	result.finalPackageDir = finalDir;
	return result;
}

void ZipInstaller::discardPrevious(const CommitResult &commit)
{
	if (!commit.previousPackageDir.isEmpty()) {
		PortableFs::removeRecursively(commit.previousPackageDir);
	}
}

bool ZipInstaller::rollback(const QString &packageId, const CommitResult &commit) const
{
	const QString finalDir = QDir(m_packagesDir).filePath(packageId);
	if (!commit.finalPackageDir.isEmpty()) {
		PortableFs::removeRecursively(finalDir);
	}
	if (commit.previousPackageDir.isEmpty()) {
		return true;
	}
	return QDir().rename(commit.previousPackageDir, finalDir);
}

bool ZipInstaller::adoptEnvironment(const CommitResult &commit)
{
	if (commit.previousPackageDir.isEmpty()) {
		return false;
	}
	const QDir previous(commit.previousPackageDir);
	const QDir current(commit.finalPackageDir);
	// An archive that ships its own venv/ or status file wins.
	if (current.exists(QString::fromLatin1("venv")) || current.exists(QString::fromLatin1(".venv_status.json"))) {
		return false;
	}
	if (!QDir().rename(previous.filePath(QString::fromLatin1("venv")), current.filePath(QString::fromLatin1("venv")))) {
		return false;
	}
	if (!QDir().rename(previous.filePath(QString::fromLatin1(".venv_status.json")),
			current.filePath(QString::fromLatin1(".venv_status.json")))) {
		// Without the status file the venv is just re-resolved; put it back.
		QDir().rename(current.filePath(QString::fromLatin1("venv")), previous.filePath(QString::fromLatin1("venv")));
		return false;
	}
	return true;
}
