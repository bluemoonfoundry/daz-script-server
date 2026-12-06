#include "DialogRules.h"

#include <QtCore/qdatetime.h>
#include <QtCore/qsettings.h>
#include <QtCore/qvariant.h>

#include "JsonStd.h"

namespace {

const char* kOrg = "DAZ 3D";
const char* kApp = "DazScriptServer";
const char* kEnabledKey = "dialogAutoDismiss";
const char* kRulesKey = "dialogRules";

// Title words and button labels a rule may never target (design doc,
// "Protected dialogs"). Overwrite / Missing Files / save prompts lose work
// when clicked through blindly.
const char* const kProtectedTitleWords[] = {
	"overwrite", "replace", "missing", "save", "delete", "discard", "quit", "exit",
};
const char* const kProtectedButtons[] = {
	"Don't Save", "Discard", "Replace", "Overwrite", "Delete", "Yes to All", "Replace All",
};

std::string str(const QString& s) { return JsonStd::escape(JsonStd::qstrToStd(s)); }

} // namespace

DialogRules::DialogRules()
	: m_enabled(false), m_autoDismissed(0)
{
	rebuildJson();
}

const char* DialogRules::scopeName()
{
#if DAZ_SDK_MAJOR_VERSION >= 6
	return "Studio6";
#else
	return "Studio4";
#endif
}

QString DialogRules::protectedReason(const QString& title, const QString& button)
{
	const QString t = title.trimmed().toLower();
	for (const char* word : kProtectedTitleWords) {
		if (t.contains(QString::fromLatin1(word)))
			return QString("title contains \"%1\"").arg(QString::fromLatin1(word));
	}
	const QString b = button.trimmed();
	for (const char* label : kProtectedButtons) {
		if (b.compare(QString::fromLatin1(label), Qt::CaseInsensitive) == 0)
			return QString("button \"%1\" can lose work").arg(QString::fromLatin1(label));
	}
	return QString();
}

QString DialogRules::protectedDialogReason(const QString& message, const QStringList& buttons)
{
	const QString m = message.toLower();
	for (const char* word : kProtectedTitleWords) {
		if (m.contains(QString::fromLatin1(word)))
			return QString("message contains \"%1\"").arg(QString::fromLatin1(word));
	}
	for (const QString& b : buttons) {
		for (const char* label : kProtectedButtons) {
			if (b.trimmed().compare(QString::fromLatin1(label), Qt::CaseInsensitive) == 0)
				return QString("dialog offers \"%1\"").arg(QString::fromLatin1(label));
		}
	}
	return QString();
}

QString DialogRules::nowIsoUtc()
{
	// Qt4's ISODate omits the zone suffix, so spell the format out.
	return QDateTime::currentDateTimeUtc().toString("yyyy-MM-dd'T'HH:mm:ss") + "Z";
}

void DialogRules::load(QStringList& outMessages)
{
	QSettings qs(kOrg, kApp);
	qs.beginGroup(scopeName());
	m_enabled = qs.value(kEnabledKey, false).toBool();
	const QString raw = qs.value(kRulesKey, QString()).toString();
	qs.endGroup();

	m_rules.clear();
	if (!raw.trimmed().isEmpty()) {
		// parseObject() wants an object at the top level; wrap the array.
		QVariantMap wrapper;
		std::string err;
		const QByteArray body = QByteArray("{\"rules\":") + raw.toUtf8() + "}";
		if (!JsonStd::parseObject(body, wrapper, err)
		    || wrapper.value("rules").type() != QVariant::List) {
			outMessages << QString("[DIALOG] stored dialog rules are not a JSON array (%1); "
			                       "no rules loaded")
			                   .arg(QString::fromUtf8(err.c_str()));
		} else {
			const QVariantList list = wrapper.value("rules").toList();
			for (int i = 0; i < list.size(); ++i) {
				const QVariantMap m = list.at(i).toMap();
				const QString title = m.value("title").toString().trimmed();
				const QString button = m.value("button").toString().trimmed();
				if (m.value("title").type() != QVariant::String || title.isEmpty()
				    || m.value("button").type() != QVariant::String || button.isEmpty()) {
					outMessages << QString("[DIALOG] skipped stored dialog rule %1: "
					                       "needs non-empty title and button").arg(i);
					continue;
				}
				if (title.size() > MAX_FIELD_CHARS || button.size() > MAX_FIELD_CHARS) {
					outMessages << QString("[DIALOG] skipped stored dialog rule %1: title or "
					                       "button longer than %2 characters").arg(i).arg(MAX_FIELD_CHARS);
					continue;
				}
				if (indexOf(title) >= 0 || m_rules.size() >= MAX_RULES) {
					outMessages << QString("[DIALOG] skipped stored dialog rule %1 (\"%2\"): "
					                       "duplicate title or over the limit").arg(i).arg(title);
					continue;
				}
				// add() refuses these, so one here was written into the settings by
				// hand. Keep it (so it can be seen and removed) but say it is inert:
				// tryAutoDismiss() checks protectedReason() before every click.
				const QString reason = protectedReason(title, button);
				if (!reason.isEmpty()) {
					outMessages << QString("[DIALOG] stored dialog rule %1 (\"%2\") is protected "
					                       "(%3) and will never fire; remove it")
					                   .arg(i).arg(title).arg(reason);
				}
				DialogRule r;
				r.title = title;
				r.button = button;
				r.addedAt = m.value("added_at").toString();
				m_rules << r;
			}
		}
	}
	outMessages << QString("[DIALOG] %1 dialog rule(s) loaded for %2; auto-dismiss %3")
	                   .arg(m_rules.size()).arg(scopeName())
	                   .arg(m_enabled ? "enabled" : "disabled");
	rebuildJson();
}

bool DialogRules::enabled() const
{
	return m_enabled;
}

void DialogRules::setEnabled(bool on)
{
	m_enabled = on;
	QSettings qs(kOrg, kApp);
	qs.beginGroup(scopeName());
	qs.setValue(kEnabledKey, on);
	qs.endGroup();
	rebuildJson();
}

DialogRules::AddResult DialogRules::add(const QString& title, const QString& button,
                                        QString* why, DialogRule* out)
{
	const QString t = title.trimmed();
	const QString b = button.trimmed();
	if (t.isEmpty() || b.isEmpty()) {
		if (why) *why = "title and button must be non-empty";
		return Invalid;
	}
	if (t.size() > MAX_FIELD_CHARS || b.size() > MAX_FIELD_CHARS) {
		if (why) *why = QString("title and button must be at most %1 characters").arg(MAX_FIELD_CHARS);
		return Invalid;
	}
	const QString reason = protectedReason(t, b);
	if (!reason.isEmpty()) {
		if (why) *why = reason;
		return Protected;
	}
	const int idx = indexOf(t);
	if (idx < 0 && m_rules.size() >= MAX_RULES) {
		if (why) *why = QString("at most %1 dialog rules; remove one first").arg(MAX_RULES);
		return LimitReached;
	}

	DialogRule r;
	r.title = t;
	r.button = b;
	r.addedAt = nowIsoUtc();
	if (idx >= 0) m_rules[idx] = r;
	else m_rules << r;
	if (out) *out = r;
	m_paused.removeAll(t);   // re-adding a paused rule resumes it
	m_clickTimes.remove(t);
	persistRules();
	rebuildJson();
	return idx >= 0 ? Replaced : Added;
}

bool DialogRules::remove(const QString& title)
{
	const int idx = indexOf(title.trimmed());
	if (idx < 0) return false;
	m_paused.removeAll(m_rules.at(idx).title);
	m_clickTimes.remove(m_rules.at(idx).title);
	m_rules.removeAt(idx);
	persistRules();
	rebuildJson();
	return true;
}

QList<DialogRule> DialogRules::rules() const
{
	return m_rules;
}

bool DialogRules::lookup(const QString& title, QString* button) const
{
	const int idx = indexOf(title.trimmed());
	if (idx < 0) return false;
	if (button) *button = m_rules.at(idx).button;
	return true;
}

void DialogRules::recordAutoClick(const DialogAuditEntry& e)
{
	m_recent.prepend(e);
	while (m_recent.size() > AUDIT_SIZE) m_recent.removeLast();
	++m_autoDismissed;
	rebuildJson();
}

bool DialogRules::isPaused(const QString& title) const
{
	return m_paused.contains(title);
}

bool DialogRules::noteClickAndMaybePause(const QString& title, long long nowMs)
{
	QList<long long>& times = m_clickTimes[title];
	times << nowMs;
	while (!times.isEmpty() && nowMs - times.first() > PAUSE_WINDOW_MS) times.removeFirst();
	if (times.size() < PAUSE_CLICKS) return false;
	times.clear();
	if (!m_paused.contains(title)) m_paused << title;
	rebuildJson();
	return true;
}

int DialogRules::autoDismissedCount() const
{
	return m_autoDismissed.load();
}

std::string DialogRules::json() const
{
	QMutexLocker lock(&m_mutex);
	return m_json;
}

int DialogRules::indexOf(const QString& title) const
{
	for (int i = 0; i < m_rules.size(); ++i) {
		if (m_rules.at(i).title == title) return i;
	}
	return -1;
}

void DialogRules::persistRules()
{
	QVariantList list;
	for (const DialogRule& r : m_rules) {
		QVariantMap m;
		m["title"] = r.title;
		m["button"] = r.button;
		m["added_at"] = r.addedAt;
		list << m;
	}
	QSettings qs(kOrg, kApp);
	qs.beginGroup(scopeName());
	qs.setValue(kRulesKey, QString::fromUtf8(JsonStd::variantToJson(list).c_str()));
	qs.endGroup();
}

void DialogRules::rebuildJson()
{
	std::string s = "{\"success\":true,\"enabled\":";
	s += m_enabled ? "true" : "false";
	s += ",\"scope\":\"";
	s += scopeName();
	s += "\",\"rules\":[";
	for (int i = 0; i < m_rules.size(); ++i) {
		const DialogRule& r = m_rules.at(i);
		if (i > 0) s += ",";
		s += "{\"title\":\"" + str(r.title) + "\",\"button\":\"" + str(r.button)
		   + "\",\"added_at\":\"" + str(r.addedAt) + "\",\"paused\":"
		   + (m_paused.contains(r.title) ? "true" : "false") + "}";
	}
	s += "],\"recent\":[";
	for (int i = 0; i < m_recent.size(); ++i) {
		const DialogAuditEntry& e = m_recent.at(i);
		if (i > 0) s += ",";
		s += "{\"title\":\"" + str(e.title) + "\",\"button\":\"" + str(e.button)
		   + "\",\"class_name\":\"" + str(e.className) + "\",\"message\":\"" + str(e.message)
		   + "\",\"at\":\"" + str(e.at) + "\"}";
	}
	s += "],\"auto_dismissed\":";
	s += std::to_string(m_autoDismissed.load());
	s += "}";

	QMutexLocker lock(&m_mutex);
	m_json.swap(s);
}
