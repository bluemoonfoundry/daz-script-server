#pragma once
// Dialog auto-dismiss rules (daz-mcp-server-dhu.2).
//
// A rule is an exact dialog title plus one button label. When a person has
// ticked "Auto-dismiss known dialogs using rules" in the pane, the modal
// sampler clicks a newly seen dialog whose title matches a rule exactly.
// Agents add and remove rules over HTTP; only the pane writes the switch.
//
// Persisted in QSettings("DAZ 3D", "DazScriptServer") under a group named for
// the major version this plugin was built for (Studio4 / Studio6), so DS4 and
// DS6 keep separate lists and named instances share their version's list.
//
// Threading: every mutator and load() runs on the Qt main thread. json() and
// autoDismissedCount() are safe from httplib worker threads: json() returns a
// std::string snapshot that the mutators rebuild under m_mutex.
//
// Plain class (no Q_OBJECT), like the rest of the service layer.

#include <atomic>
#include <string>
#include <QtCore/qhash.h>
#include <QtCore/qlist.h>
#include <QtCore/qmutex.h>
#include <QtCore/qstring.h>
#include <QtCore/qstringlist.h>

struct DialogRule {
	QString title;
	QString button;
	QString addedAt;   // ISO-8601 UTC
};

struct DialogAuditEntry {
	QString title;
	QString button;
	QString className;
	QString message;
	QString at;        // ISO-8601 UTC
};

class DialogRules {
public:
	static const int MAX_RULES = 50;
	static const int AUDIT_SIZE = 20;
	// Longest title or button a rule may hold (after trimming). Real dialog
	// titles and labels are far shorter; this bounds QSettings and /dialog/rules.
	static const int MAX_FIELD_CHARS = 256;
	// A rule that auto-clicks PAUSE_CLICKS times within PAUSE_WINDOW_MS is
	// paused (a dialog that reopens after every click would otherwise lock
	// the person out). Re-adding the rule resumes it.
	static const int PAUSE_CLICKS = 5;
	static const long long PAUSE_WINDOW_MS = 10000;
	enum AddResult { Added, Replaced, Protected, LimitReached, Invalid };

	DialogRules();

	// "Studio4" or "Studio6", fixed at compile time.
	static const char* scopeName();

	// Why a rule for this title/button may never exist or fire; empty when
	// allowed. Case-insensitive substring on the title, case-insensitive
	// equality on the button: the deny side only ever makes us click less.
	static QString protectedReason(const QString& title, const QString& button);

	// Why the open dialog itself may not be auto-clicked, whatever the rule:
	// its message contains a protected title word, or it offers a protected
	// button (a save prompt offers "Discard" whichever button the rule names).
	// Empty when allowed. Catches rules on generic titles ("DAZ Studio").
	static QString protectedDialogReason(const QString& message, const QStringList& buttons);

	// Current time as ISO-8601 UTC ("2026-12-04T10:15:00Z").
	static QString nowIsoUtc();

	// Read the switch and rules from QSettings. Bad entries are skipped and
	// reported; an unparseable list loads no rules and is left untouched in
	// storage until the next successful add()/remove().
	void load(QStringList& outMessages);

	bool enabled() const;
	void setEnabled(bool on);   // persists; only the pane UI calls this

	// Trims both fields; over MAX_FIELD_CHARS is Invalid. *why explains Protected / LimitReached / Invalid;
	// *out receives the stored rule on Added / Replaced.
	AddResult add(const QString& title, const QString& button, QString* why, DialogRule* out);
	bool remove(const QString& title);   // persists; false when no rule had that title
	QList<DialogRule> rules() const;
	bool lookup(const QString& title, QString* button) const;   // exact trimmed title

	void recordAutoClick(const DialogAuditEntry& e);

	bool isPaused(const QString& title) const;
	// Note an auto-click of title at nowMs; true when this click pauses the
	// rule (PAUSE_CLICKS within PAUSE_WINDOW_MS).
	bool noteClickAndMaybePause(const QString& title, long long nowMs);
	int autoDismissedCount() const;

	// GET /dialog/rules body.
	std::string json() const;

private:
	void persistRules();
	void rebuildJson();
	int indexOf(const QString& title) const;

	bool m_enabled;
	QList<DialogRule> m_rules;
	QList<DialogAuditEntry> m_recent;   // newest first, at most AUDIT_SIZE
	std::atomic<int> m_autoDismissed;
	QHash<QString, QList<long long> > m_clickTimes;   // per title, recent auto-click times
	QStringList m_paused;                             // titles paused by the loop breaker

	mutable QMutex m_mutex;   // guards m_json
	std::string m_json;
};
