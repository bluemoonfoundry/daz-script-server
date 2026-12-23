// Lifecycle behavior tests for AsyncRequestManager. Needs Qt Core only (no Daz
// SDK). The wake-up/kill-render notifications target the pane, so they are
// pointed at nullptr here and the "main thread" is driven by hand.
#include "AsyncRequestManager.h"

#include <QtCore/qdir.h>
#include <QtCore/qfile.h>
#include <QtCore/qtemporarydir.h>
#include <QtCore/qlogging.h>

#include <cstdio>
#include <string>

static int g_failures = 0;

#define CHECK(cond)                                                              \
	do {                                                                         \
		if (!(cond)) {                                                           \
			std::fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
			++g_failures;                                                        \
		}                                                                        \
	} while (0)

static bool has(const std::string& s, const char* sub) {
	return s.find(sub) != std::string::npos;
}

static QString submitScript(AsyncRequestManager& m, const char* script = "1") {
	AsyncRequestManager::SubmitResult r =
		m.submit(QString::fromLatin1(script), QString(), QString(), QVariantMap(),
		         QString::fromLatin1("req"), QString::fromLatin1("corr"));
	CHECK(r.accepted);
	return r.id;
}

static std::string statusOf(AsyncRequestManager& m, const QString& id) {
	return m.getStatusJson(id.toStdString()).second;
}

// Drive one job through the main-thread calls and finish it.
static void runToCompletion(AsyncRequestManager& m, const QString& id, bool ok = true) {
	QString got, script, file;
	QVariantMap args;
	CHECK(m.dequeueNext(got, script, file, args));
	CHECK(got == id);
	CHECK(m.markRunning(id));
	bool wasCancelled = false;
	QString renderError;
	m.markCompleted(id, ok, QVariant(1), QStringList(), ok ? QString() : QString::fromLatin1("boom"),
	                wasCancelled, renderError);
	m.clearCurrent();
}

static void testHappyPath() {
	AsyncRequestManager m(nullptr);
	QString id = submitScript(m);
	CHECK(has(statusOf(m, id), "\"status\":\"queued\""));

	QString got, script, file;
	QVariantMap args;
	CHECK(m.dequeueNext(got, script, file, args));
	CHECK(got == id);
	CHECK(script == QString::fromLatin1("1"));
	CHECK(m.markRunning(id));
	CHECK(has(statusOf(m, id), "\"status\":\"running\""));

	bool wasCancelled = true;
	QString renderError;
	m.markCompleted(id, true, QVariant(1), QStringList(), QString(), wasCancelled, renderError);
	m.clearCurrent();
	CHECK(!wasCancelled);
	CHECK(has(statusOf(m, id), "\"status\":\"completed\""));
}

static void testOneJobAtATime() {
	AsyncRequestManager m(nullptr);
	QString a = submitScript(m);
	QString b = submitScript(m);
	QString got, script, file;
	QVariantMap args;
	CHECK(m.dequeueNext(got, script, file, args) && got == a);
	// The main thread is still busy with a: b must wait.
	CHECK(!m.dequeueNext(got, script, file, args));
	m.clearCurrent();
	CHECK(m.dequeueNext(got, script, file, args) && got == b);
}

static void testCancelQueued() {
	AsyncRequestManager m(nullptr);
	QString id = submitScript(m);
	std::pair<int, std::string> r = m.cancelJson(id.toStdString(), "127.0.0.1");
	CHECK(r.first == 200);
	CHECK(has(statusOf(m, id), "\"status\":\"cancelled\""));
	// Removed from the queue: nothing left to dequeue.
	QString got, script, file;
	QVariantMap args;
	CHECK(!m.dequeueNext(got, script, file, args));
	// A second cancel of a finished job is refused.
	CHECK(m.cancelJson(id.toStdString(), "127.0.0.1").first == 400);
}

static void testCancelRunning() {
	AsyncRequestManager m(nullptr);
	QString id = submitScript(m);
	QString got, script, file;
	QVariantMap args;
	CHECK(m.dequeueNext(got, script, file, args));
	CHECK(m.markRunning(id));

	CHECK(m.cancelJson(id.toStdString(), "127.0.0.1").first == 200);
	CHECK(m.isCancelRequested(id));
	CHECK(has(statusOf(m, id), "\"status\":\"cancel_requested\""));

	// The script could not be interrupted, so it still finishes: the outcome is
	// recorded, not discarded.
	bool wasCancelled = true;
	QString renderError;
	m.markCompleted(id, true, QVariant(1), QStringList(), QString(), wasCancelled, renderError);
	m.clearCurrent();
	CHECK(!wasCancelled);
	CHECK(has(statusOf(m, id), "\"status\":\"completed_after_cancel_request\""));
}

static void testCancelBeforeStartedIsSkipped() {
	// Cancel lands after the dequeue but before the job starts (the window in
	// processNextAsyncRequest()). The client is told "cancelled", so the job
	// must not start and must not be revived to RUNNING (daz-script-server-ia6j).
	AsyncRequestManager m(nullptr);
	QString id = submitScript(m);
	QString got, script, file;
	QVariantMap args;
	CHECK(m.dequeueNext(got, script, file, args));
	CHECK(m.cancelJson(id.toStdString(), "127.0.0.1").first == 200);
	CHECK(has(statusOf(m, id), "\"status\":\"cancelled\""));
	CHECK(!m.markRunning(id));
	CHECK(has(statusOf(m, id), "\"status\":\"cancelled\""));
	m.clearCurrent();
	// The queue moves on to the next job.
	QString next = submitScript(m);
	CHECK(m.dequeueNext(got, script, file, args) && got == next);
	CHECK(m.markRunning(next));
}

static void testFailedJob() {
	AsyncRequestManager m(nullptr);
	QString id = submitScript(m);
	runToCompletion(m, id, false);
	CHECK(has(statusOf(m, id), "\"status\":\"failed\""));
}

static void testQueueCapacity() {
	AsyncRequestManager m(nullptr);
	const int cap = m.maxQueueDepth();
	for (int i = 0; i < cap; ++i)
		submitScript(m);
	AsyncRequestManager::SubmitResult r =
		m.submit(QString::fromLatin1("1"), QString(), QString(), QVariantMap(),
		         QString::fromLatin1("req"), QString::fromLatin1("corr"));
	CHECK(!r.accepted);
	CHECK(r.error.contains(QString::fromLatin1("Queue full")));
}

static void testUnknownRequest() {
	AsyncRequestManager m(nullptr);
	CHECK(m.getStatusJson("nope").first == 404);
	CHECK(m.cancelJson("nope", "127.0.0.1").first == 404);
}

static void testCancelAllPending() {
	AsyncRequestManager m(nullptr);
	QString queued = submitScript(m);
	QString running = submitScript(m);
	QString got, script, file;
	QVariantMap args;
	CHECK(m.dequeueNext(got, script, file, args) && got == queued);
	CHECK(m.markRunning(queued));
	m.cancelAllPending(QString::fromLatin1("Server stopped"));
	CHECK(has(statusOf(m, queued), "\"status\":\"cancelled\""));
	CHECK(has(statusOf(m, running), "\"status\":\"cancelled\""));
}

static void testStaleThenLateCompletion() {
	AsyncRequestManager m(nullptr);
	QString id = submitScript(m);
	QString got, script, file;
	QVariantMap args;
	CHECK(m.dequeueNext(got, script, file, args));
	CHECK(m.markRunning(id));
	CHECK(m.failStaleRunning(-1) == 1);
	CHECK(has(statusOf(m, id), "\"status\":\"stale\""));
	bool wasCancelled = false;
	QString renderError;
	m.markCompleted(id, true, QVariant(1), QStringList(), QString(), wasCancelled, renderError);
	m.clearCurrent();
	CHECK(has(statusOf(m, id), "\"status\":\"completed_after_stale\""));
}

static void testReportFileTruncatedOnAccept() {
	QTemporaryDir dir;
	CHECK(dir.isValid());
	const QString path = QDir(dir.path()).filePath(QString::fromLatin1("report.jsonl"));
	{
		QFile f(path);
		CHECK(f.open(QIODevice::WriteOnly));
		f.write("{\"stale\":true}\n");
	}
	AsyncRequestManager m(nullptr);
	AsyncRequestManager::SubmitResult r =
		m.submit(QString::fromLatin1("1"), QString(), path, QVariantMap(),
		         QString::fromLatin1("req"), QString::fromLatin1("corr"));
	CHECK(r.accepted);
	CHECK(QFile(path).size() == 0);
}

static void testRejectedSubmitKeepsReportFile() {
	QTemporaryDir dir;
	CHECK(dir.isValid());
	const QString path = QDir(dir.path()).filePath(QString::fromLatin1("keep.jsonl"));
	const QByteArray content("{\"existing\":true}\n");
	{
		QFile f(path);
		CHECK(f.open(QIODevice::WriteOnly));
		f.write(content);
	}
	AsyncRequestManager m(nullptr);
	for (int i = 0; i < m.maxQueueDepth(); ++i)
		submitScript(m);
	AsyncRequestManager::SubmitResult r =
		m.submit(QString::fromLatin1("1"), QString(), path, QVariantMap(),
		         QString::fromLatin1("req"), QString::fromLatin1("corr"));
	CHECK(!r.accepted);
	QFile f(path);
	CHECK(f.open(QIODevice::ReadOnly));
	CHECK(f.readAll() == content);
}

static void testReportInitFailureReleasesReservation() {
	QTemporaryDir dir;
	CHECK(dir.isValid());
	const QString bad = QDir(dir.path()).filePath(QString::fromLatin1("no/such/dir/r.jsonl"));
	AsyncRequestManager m(nullptr);
	for (int i = 0; i < m.maxQueueDepth() - 1; ++i)
		submitScript(m);
	AsyncRequestManager::SubmitResult r =
		m.submit(QString::fromLatin1("1"), QString(), bad, QVariantMap(),
		         QString::fromLatin1("req"), QString::fromLatin1("corr"));
	CHECK(!r.accepted);
	CHECK(r.error.contains(QString::fromLatin1("Cannot initialize reportFile")));
	submitScript(m); // the last slot must still be free
}

static void quiet(QtMsgType, const QMessageLogContext&, const QString&) {}

int main() {
	// invokeMethod on a null notify target warns on every submit; keep output readable.
	qInstallMessageHandler(quiet);
	testHappyPath();
	testOneJobAtATime();
	testCancelQueued();
	testCancelRunning();
	testCancelBeforeStartedIsSkipped();
	testFailedJob();
	testQueueCapacity();
	testUnknownRequest();
	testCancelAllPending();
	testStaleThenLateCompletion();
	testReportFileTruncatedOnAccept();
	testRejectedSubmitKeepsReportFile();
	testReportInitFailureReleasesReservation();
	if (g_failures) {
		std::fprintf(stderr, "%d check(s) failed\n", g_failures);
		return 1;
	}
	std::puts("all async lifecycle tests passed");
	return 0;
}
