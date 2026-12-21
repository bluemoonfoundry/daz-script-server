#pragma once
#include <memory>
#include <map>
#include <atomic>
#include <functional>
#include <string>
#include <utility>
#include <vector>
#include <dzpane.h>
#include "ServerRunState.h"
#include <QtCore/qpair.h>
#include <QtCore/qthread.h>
#include <QtCore/qstringlist.h>
#include <QtCore/qvariant.h>
#include <QtCore/qbytearray.h>
#include <QtCore/qatomic.h>
#include <QtCore/qmutex.h>
#include <QtCore/qdatetime.h>
#include <QtCore/qtimer.h>
#include <QtCore/qmetatype.h>
#include <QtCore/qpointer.h>
#include <QtCore/qsemaphore.h>
#if DAZ_SDK_MAJOR_VERSION >= 6
// These widget classes moved from QtGui to QtWidgets in Qt5/6.
#include <QtWidgets/qspinbox.h>
#include <QtWidgets/qlineedit.h>
#include <QtWidgets/qpushbutton.h>
#include <QtWidgets/qlabel.h>
#include <QtWidgets/qtextedit.h>
#include <QtWidgets/qcheckbox.h>
#include <QtWidgets/qgroupbox.h>
#include <QtWidgets/qlistwidget.h>
#else
#include <QtGui/qspinbox.h>
#include <QtGui/qlineedit.h>
#include <QtGui/qpushbutton.h>
#include <QtGui/qlabel.h>
#include <QtGui/qtextedit.h>
#include <QtGui/qcheckbox.h>
#include <QtGui/qgroupbox.h>
#include <QtGui/qlistwidget.h>
#endif

#include "AuthenticationService.h"
#include "RateLimiterService.h"
#include "IPWhitelistService.h"
#include "ArtifactRoots.h"
#include "ScriptRegistry.h"
#include "PluginRouteRegistry.h"
#include "MetricsCollector.h"
#include "DialogRules.h"
#include "RequestHandler.h"
#include "AsyncRequestManager.h"
#include "IdempotencyCache.h"
#include "SettingsService.h"
#include "ServerSettings.h"
#include "ServerConfig.h"
#include "SceneEventBroker.h"
#include "RenderProgressBroker.h"
#include "IrayProgress.h"
#include "ArtifactThumbnail.h"

#include "HttpResult.h"

// Forward-declare httplib::Server — httplib.h included only in DzScriptServerPane.cpp
namespace httplib { class Server; struct Request; struct Response; }

class DzScript;
class GeometryFramesHandler;  // fork: GeometryExport.h
class ServerListenThread;     // DzScriptServerPane.cpp

class DzScriptServerPane : public DzPane {
	Q_OBJECT
	Q_PROPERTY(int     nPort    READ getPort    WRITE setPort)
	Q_PROPERTY(QString sHost    READ getHost    WRITE setHost)
	Q_PROPERTY(bool    bRunning READ isRunning)

public:
	DzScriptServerPane();
	~DzScriptServerPane();

	Q_INVOKABLE int     getPort()  const { return m_nPort; }
	Q_INVOKABLE void    setPort(int p)   { m_nPort = p; }
	Q_INVOKABLE QString getHost()  const { return m_sHost; }
	Q_INVOKABLE void    setHost(const QString& h) { m_sHost = h; }
	Q_INVOKABLE bool    isRunning() const { return m_bRunning.load(); }

	// Plugin route registration — called by companion plugins loaded in the same process.
	// Registers method+path on the httplib server immediately (or at next server start if
	// the server is not yet running).
	// receiver must expose slotName as Q_INVOKABLE with signature HttpResult(QByteArray,QByteArray).
	Q_INVOKABLE bool registerPluginRoute(const QString& method, const QString& path,
	                                     QObject* receiver, const QString& slotName);
	// Same, attributing the route to a companion plugin (see
	// registerCompanionPlugin). A plugin name not yet registered is added
	// with no version. Returns false (and registers nothing) if pluginName is
	// not a valid plugin name.
	Q_INVOKABLE bool registerPluginRoute(const QString& method, const QString& path,
	                                     QObject* receiver, const QString& slotName,
	                                     const QString& pluginName);
	Q_INVOKABLE void unregisterPluginRoute(const QString& method, const QString& path);

	// Companion-plugin discovery registry, listed in GET /capabilities under
	// "companion_plugins" with each plugin's routes. name: 1-64 chars of
	// [A-Za-z0-9._-] (e.g. "daz-bridge-usd"); version: 1-64 printable chars.
	// Re-registering a name updates its version/description. Returns false on
	// an invalid name or version.
	Q_INVOKABLE bool registerCompanionPlugin(const QString& name, const QString& version,
	                                         const QString& description);
	// Removes the plugin and every route attributed to it.
	Q_INVOKABLE void unregisterCompanionPlugin(const QString& name);

	// Registers (true) or removes (false) the built-in test routes under
	// /_selftest/ that live tests use to exercise the companion-plugin route
	// path without a second plugin; see PluginRouteSelfTest.h. Returns true
	// when every route was registered (or removed).
	Q_INVOKABLE bool setPluginRouteSelfTest(bool enabled);

public slots:
	Q_INVOKABLE void startServer();
	Q_INVOKABLE void stopServer();

	// Called on the main thread through callOnMainThread() from httplib handler threads.
	// Returns HttpResult (status, jsonBody) so handlers can set the correct HTTP status code.
	Q_INVOKABLE HttpResult handleExecuteRequest(const QByteArray& jsonBody, const QByteArray& clientIP, qint64 acceptedAtMs);
	Q_INVOKABLE HttpResult handleRegisterScript(const QByteArray& jsonBody, const QByteArray& clientIP);
	Q_INVOKABLE HttpResult handleRegistryExecuteRequest(const QByteArray& scriptText, const QByteArray& scriptId, const QByteArray& requestBody, const QByteArray& clientIP, qint64 acceptedAtMs);

	// On Studio 6 these are called directly from HTTP workers and use only local,
	// reentrant Qt Core values plus mutex-protected services. Studio 4 routes them
	// through callOnMainThread() because its JSON parser uses QScriptEngine.
	// Neither path touches GUI, DzScript, or DAZ SDK state off the main thread.
	// The script limit is an immutable snapshot captured before server start.
	// correlationId is the job route's resolved X-Correlation-Id, stored on the job.
	Q_INVOKABLE HttpResult handleAsyncExecuteEnqueue(const QByteArray& jsonBody,
	                                                const QByteArray& clientIP,
	                                                int maxScriptLengthKB,
	                                                const QByteArray& correlationId,
	                                                qint64 arrivedAtMs);
	Q_INVOKABLE HttpResult handleAsyncScriptEnqueue(const QByteArray& scriptBytes,
	                                                const QByteArray& scriptIdBytes,
	                                                const QByteArray& bodyBytes,
	                                                const QByteArray& correlationId,
	                                                qint64 arrivedAtMs);

	// Render enqueue still builds Daz/Qt render work on the main thread.
	Q_INVOKABLE HttpResult handleAsyncRenderEnqueue(const QByteArray& jsonBody,
	                                               const QByteArray& correlationId, qint64 arrivedAtMs);
	Q_INVOKABLE HttpResult handleAsyncRenderBatchEnqueue(const QByteArray& jsonBody,
	                                                    const QByteArray& correlationId, qint64 arrivedAtMs);
	Q_INVOKABLE HttpResult handleAsyncRenderAnimationEnqueue(const QByteArray& jsonBody,
	                                                        const QByteArray& correlationId, qint64 arrivedAtMs);
	// Main thread. False only when the scene has no camera with this label;
	// a pre-flight script that fails to run lets the job through (s2uz).
	bool renderCameraExists(const QString& camera);

	// Scene I/O helpers — called on the main thread through callOnMainThread().
	Q_INVOKABLE HttpResult handleSaveCopy(const QByteArray& jsonBody);

	// POST /dialog/respond (0d4). The click runs in its own event-loop pass,
	// not inside the HTTP call: a button whose handler opens another modal
	// doesn't return until that one closes, and the request would wait for
	// it. handleDialogRespond() validates and queues the click; the worker
	// then waits on `done` until the handler has returned or is pumping a
	// nested event loop (a nested modal), and answers with `result`.
	// Created by the worker, shared with the main thread. (Outside the
	// slots section: Qt4's moc refuses a struct there.)
public:
	struct DialogClick {
		DialogClick() : queued(false), finished(0) {}
		bool       queued;     // main thread sets before the HTTP call returns
		QAtomicInt finished;   // 0 -> 1 once, by whoever sets result first
		HttpResult result;     // set before done.release()
		QSemaphore done;
		// Main thread only:
		QPointer<QWidget> dialog;
		QString wanted, title, className;
	};
	typedef std::shared_ptr<DialogClick> DialogClickPtr;
public slots:
	// Main thread, run even while a server script is running (the script that
	// opened the dialog is blocked inside it). Checks the request against
	// QApplication::activeModalWidget() and queues runQueuedDialogClick().
	// Returns an error (click->queued stays false), or the body to send if
	// the click isn't confirmed in time; see DialogRespondHandler.
	HttpResult handleDialogRespond(const QByteArray& jsonBody, const DialogClickPtr& click);
	// POST /dialog/rules and DELETE /dialog/rules?title= (dhu.2). Main thread.
	HttpResult handleDialogRuleAdd(const QByteArray& jsonBody);
	HttpResult handleDialogRuleRemove(bool hasTitle, const QByteArray& titleUtf8);
	// Re-fill the pane's rule list from m_dialogRules (main thread; no-op before buildUi()).
	void refreshDialogRulesList();
	// MAIN THREAD. Re-reads QApplication::activeModalWidget() into the modal
	// snapshot (pollProgressBusy() every tick, and right after a dialog click).
	void sampleModal(long long nowMs, bool progressActive);

	// GET /capabilities — main thread (reads render engines live from DzRenderMgr).
	// Also refreshes the snapshot served while the main thread is busy.
	Q_INVOKABLE HttpResult handleCapabilitiesRequest();

	// GET /artifacts/{id}/{artifact_id}?thumbnail=<px> — main thread. job is an
	// ArtifactThumbnail::Job* posted with Qt::QueuedConnection by the HTTP worker,
	// which waits on job->done with a timeout (see serveArtifactThumbnail()).
	Q_INVOKABLE void handleThumbnailJob(qulonglong job);

	// Sync /execute and /scripts/:id/execute — main thread. call is a
	// MainThreadCall::Call* posted with Qt::QueuedConnection by the HTTP worker,
	// which gives up if it is not started in time (see MainThreadCall.h).
	Q_INVOKABLE void handleMainThreadCall(qulonglong call);

	void appendLog(const QString& line);
	// Worker-thread-safe: accepts log data as QByteArray (whose ~QByteArray calls qFree,
	// not ::free, so it is safe to construct/destroy on httplib worker threads).
	void appendLogBytes(const QByteArray& data);
public:
	// ANY THREAD. Queues "[HH:mm:ss] <line>" for the log pane (appendLogBytes on
	// the main thread). Builds only std::string/QByteArray, so worker-safe.
	void postLog(const std::string& line);
protected:
	// Q_INVOKABLE: HTTP workers queue it by name (QMetaObject::invokeMethod);
	// as a plain member that call failed and the label never refreshed (dyh1).
	Q_INVOKABLE void updateActiveRequestsLabel();
	Q_INVOKABLE void updateEventClientsLabel();

public:
	// Observability — called from HTTP threads (thread-safe; no Qt string ops on worker threads)
	std::string getHealthJson() const;
	std::string getMetricsJson() const;

	// Iray "Rendering Converged Ratio" as a percent (Daz default 95), or -1 if
	// it cannot be read. MAIN THREAD ONLY (touches the render manager).
	double      convergenceTarget() const;

	// Main-thread busy state — called from HTTP threads (lock-free atomic read via SceneEventBroker)
	bool        isMainThreadBusy() const;
	// Modal dialog state — sampled on the main thread by pollProgressBusy();
	// workers read only the atomic flag or mutex-copied std::string snapshot.
	struct ModalSnapshot {
		bool                     active;
		std::string              className;
		std::string              title;
		std::string              message;
		std::vector<std::string> buttons;
		long long                openedAtMs;

		ModalSnapshot() : active(false), openedAtMs(0) {}
	};
	// MAIN THREAD. Auto-dismiss by rule for a newly seen modal (dhu.2); queues
	// runPendingAutoDismiss() to do the click.
	void tryAutoDismiss(QWidget* modal, const ModalSnapshot& snap);
	bool          isModalBlocked() const { return m_modalBlocked.load(); }
	ModalSnapshot modalSnapshot() const;
	std::string   modalBlockedErrorJson() const;
	// GET /dialog — worker-safe: the snapshot as {"active":...,"class_name":...}
	// (the same object as the 423 body's "modal"), or {"active":false}.
	std::string   modalJson() const;
	std::string   dialogRulesJson() const { return m_dialogRules.json(); }   // worker-safe
	long long     mainThreadStallMs() const;
	// How long a worker waits for the main thread to start its call before
	// answering 503 (the request timeout; fixed while the server runs).
	int         mainThreadQueueTimeoutSec() const { return m_nQueueTimeoutSec; }
	std::string mainThreadBusyMessage() const;

	// Last capabilities document built on the main thread, with render engines
	// marked source "snapshot". Served by GET /capabilities while the main thread
	// is busy. Mutex-protected; empty until the server has started.
	QByteArray  capabilitiesSnapshot() const;

	// Identity of this server run: a fresh random ID on every startServer(),
	// so clients can tell a restart (and the loss of in-memory jobs and
	// idempotency records) from a slow response. Written on the main thread
	// before the listen thread starts; read-only while the server runs.
	QByteArray  serverInstanceId() const { return m_serverInstanceId; }

	// Monotonic counter, reset on each server start, bumped on every structural
	// scene change (SceneEventBroker) and after every executed script or job
	// (scripts may mutate anything). Equal values => no observed change.
	int         sceneRevision() const { return m_sceneRevision.fetchAndAddOrdered(0); }

	// Script Registry operations — called from HTTP threads (mutex-protected, no Qt string ops)
	std::string                 listScriptsJson() const;
	std::pair<int, std::string> deleteRegistryScriptJson(const std::string& id, const std::string& clientIP);
	bool                        lookupRegistryScript(const std::string& id, std::string& outScript) const;

	// Async request management — called from HTTP threads (delegated to AsyncRequestManager)
	// Qt value types here are protected by AsyncRequestManager's mutex and are
	// only called directly from documented reentrant Studio 6 worker paths.
	QString              enqueueAsyncRequest(const QString& scriptText, const QString& scriptFile,
	                                         const QString& reportFile, const QVariantMap& args,
	                                         const QString& idPrefix, const QString& correlationId,
	                                         qint64 arrivedAtMs,
	                                         qint64& outSubmittedAt, QString& outError);
	std::pair<int, std::string> getAsyncStatusJson(const std::string& requestId);
	std::pair<int, std::string> getAsyncResultJson(const std::string& requestId, bool doWait, int timeoutSec,
	                                               const std::function<bool()>& isClientGone);
	std::pair<int, std::string> cancelAsyncRequestJson(const std::string& requestId, const std::string& clientIP);
	std::pair<int, std::string> cancelRenderRequestJson(const std::string& requestId, const std::string& clientIP);
	std::string                 listAsyncRequestsJson(const std::string& statusFilter);

private slots:
	void runPendingAutoDismiss();   // dhu.2, queued by tryAutoDismiss()
	void runQueuedDialogClick();    // 0d4, queued by handleDialogRespond()
	void noteDialogClicksDispatched();   // 0d4, queued just before a click
	// MAIN THREAD: samples DzProgress/DzBackgroundProgress into m_progressBusy.
	void pollProgressBusy();
	void onStartClicked();
	void onStopClicked();
	void onMessagePosted(const QString& msg);
	void onCopyTokenClicked();
	void onRegenTokenClicked();
	void onAuthEnabledChanged(int state);
	void onClearLogClicked();
	void onIpWhitelistEnabledChanged(int state);
	void onArtifactRootsEnabledChanged(int state);
	void onRateLimitEnabledChanged(int state);
	void onDialogAutoDismissToggled(bool on);   // dhu.2
	void onDialogRuleRemoveClicked();          // dhu.2
	void onAutoStartChanged(int state);
	void onStaleTimeoutChanged(int minutes);

	// Async execution (runs on main thread via Qt event loop)
	void processNextAsyncRequest();
	void cleanupExpiredRequests();
	void killRenderOnMainThread();
	// Polls a listener that outlived the stop timeout; frees it once it exits.
	void reapDrainedServer();

private:
	// Stops brokers and the HTTP server, joins the listen thread (pumping
	// non-input events so blocked main-thread calls can finish), then frees
	// thread, server and brokers. On join timeout the pane keeps owning them (and refuses to start) until they drain; never
	// terminate()d. Used by stopServer() and by a failed bind in startServer().
	void teardownServer();
	// Free the joined listener, server and brokers (everything teardownServer
	// owns). Only valid once the listen thread has exited.
	void releaseDrainedServer();
	void scheduleDrainReap();

	void   setupRoutes();
	// Job routes (execute, async submit, render submit): write chain, then
	// X-Correlation-Id / Idempotency-Key handling, then the handler, then the
	// identity stamp (server_instance_id, correlation_id, scene_revision).
	void   runJobRoute(const httplib::Request& req, httplib::Response& res,
	                   IRequestHandler* handler, bool idempotent);
	// Sync job routes: take a concurrent-request slot (429 when none is free),
	// then runJobRoute() without idempotency.
	void   runSyncJobRoute(const httplib::Request& req, httplib::Response& res,
	                       IRequestHandler* handler);
	void   applyPluginRoutes();
	// HTTP worker: GET /artifacts/:job_id/:artifact_id?thumbnail=<px>[&format=].
	// Decoding happens on the main thread via handleThumbnailJob().
	void   serveArtifactThumbnail(const httplib::Request& req, httplib::Response& res);
	void   buildUi();   // constructor only (PaneUi.cpp)
	void   updateUI();
	DzScript* ensurePersistentScript();
	void      endProgressOfCancelledRender(const QString& requestId);

	// Live Iray progress (main thread only). beginIrayProgress() opens the
	// request's log tail when its render starts; endIrayProgress() drops it on
	// every terminal path. sampleIrayProgress() is called by pollProgressBusy()
	// and publishes at most one reading per second.
	QString   irayLogPath() const;
	void      beginIrayProgress(const QString& requestId);
	void      endIrayProgress(const QString& requestId);
	void      sampleIrayProgress();

	// One script run on the persistent DzScript with print() output captured
	// (yau7.5.1). Loads scriptFile when set, else runs scriptText. MAIN THREAD.
	struct CapturedScriptRun {
		bool        loaded;    // false: scriptFile could not be loaded (not run)
		bool        success;
		QVariant    result;
		QStringList output;
		QString     error;     // "Line N: message" when the line is known
		CapturedScriptRun() : loaded(true), success(false) {}
	};
	CapturedScriptRun runCapturedScript(const QString& scriptFile, const QString& scriptText,
	                                    const QVariantMap& args);
	QString buildResponseJson(bool success,
	                          const QVariant& result,
	                          const QStringList& output,
	                          const QVariant& error,
	                          const QString& requestId = QString(),
	                          qint64 queueWaitMs = -1,
	                          qint64 execMs = -1);

	void    loadSettings();
	void    saveSettings();
	void    applySettings(const ServerSettings& s);
	QByteArray  buildCapabilitiesJson(const QString& engineSource) const;   // main thread only
	void        refreshCapabilitiesSnapshot();

	// Server state
	httplib::Server* m_pServer;
	ServerListenThread* m_pServerThread;   // defined in DzScriptServerPane.cpp (keeps httplib out)
	// One per Start. Every route handler holds it open while it can reach this
	// pane; close() on stop/disposal ends long polls and refuses new work, and
	// the pane is only freed once it is idle (daz-script-server-qp71).
	std::shared_ptr<ServerRunState> m_run;
	int              m_nPort;
	QString          m_sHost;
	QByteArray       m_hostUtf8;
	// Written on the main thread, read by HTTP workers (GET /health).
	std::atomic<bool> m_bRunning;
	int              m_nQueueTimeoutSec;
	bool             m_bAutoStart;

	// Configurable limits
	int              m_nMaxConcurrentRequests;
	int              m_nMaxBodySizeMB;
	int              m_nMaxScriptLengthKB;
	int              m_nStaleJobTimeoutMin;   // main thread only; applied live

	// Log capture during script execution
	QStringList m_capturedLogLines;
	bool        m_bCapturingLog;

	// Non-empty only while processNextAsyncRequest() is running a render
	// request (id starting "rnd-"). onMessagePosted() checks this to scan
	// captured lines for [DAZPY_FRAME] n/total markers (emitted by
	// buildAnimationRenderScript's per-frame loop) and forward them to
	// m_pRenderProgress/m_pAsyncMgr as progress updates.
	QString     m_sCurrentRenderId;

	// Live Iray progress state (main thread only).
	std::map<QString, std::shared_ptr<IrayProgress::LogTail> > m_irayTails;
	QString     m_irayTargetFor;     // request the cached target belongs to
	double      m_irayTarget = -1;      // convergence target percent, -1 unreadable
	long long   m_lastIraySampleMs = 0;

	// Persistent DzScript instance, reused (via clear()) across every script
	// execution instead of constructing/destroying one per request. All
	// execution is serialized onto this (the main) thread — synchronously for
	// sync requests and by a queued wake-up for async requests — so reuse is
	// sequential, not concurrent. See runDazScript() in the .cpp.
	DzScript* m_pPersistentScript;

	// ── Settings service ─────────────────────────────────────────────────────
	SettingsService       m_settingsService;

	// ── Service objects ───────────────────────────────────────────────────────
	AuthenticationService m_auth;
	RateLimiterService    m_rateLimiter;
	IPWhitelistService    m_ipWhitelist;
	ArtifactRoots         m_artifactRoots;   // GET /artifacts trust boundary
	MetricsCollector      m_metrics;
	DialogRules           m_dialogRules;   // dhu.2: auto-dismiss rules + switch
	struct PendingDismiss {
		QPointer<QWidget> dialog;
		QString title, button, message, className;
	};
	PendingDismiss        m_pendingDismiss;   // set by tryAutoDismiss(), main thread
	// /dialog/respond clicks (0d4), main thread: queued by handleDialogRespond()
	// in order, one runQueuedDialogClick() each; and clicks whose handler is
	// still on the stack (a nested modal may be open inside it).
	QList<DialogClickPtr> m_queuedDialogClicks;
	QList<DialogClickPtr> m_dialogClicksInFlight;
	void finishDialogClick(const DialogClickPtr& click, const HttpResult& result);
	HttpResult dialogClickResult(const DialogClickPtr& click, bool returned, bool sampled) const;
	QList<QPointer<QWidget> > m_consideredModals;   // modals already offered to auto-dismiss (main thread)

	QAtomicInt       m_nActiveRequests;  // Current concurrent requests (atomic: written from HTTP threads)

	// Script Registry (session-only, in-memory; see ScriptRegistry.h)
	ScriptRegistry m_scriptRegistry;

	// ── Async Request Infrastructure ─────────────────────────────────────────
	//
	// THREADING MODEL:
	//   HTTP threads: call enqueueAsyncRequest() / getAsyncStatusJson() / etc.,
	//                 which delegate to AsyncRequestManager (mutex-protected).
	//   Main thread:  processNextAsyncRequest() dequeues and executes serially.
	//                 All DzScript execution happens here, same as sync path.
	//
	// IMPORTANT: processNextAsyncRequest() blocks the main thread (and thus the
	// Qt event loop) for the full duration of each script execution.  That is
	// intentional — DAZ Studio's API is single-threaded.  Status queries are
	// served directly from AsyncRequestManager's mutex-protected map without
	// needing the main thread, so polling always returns promptly.

	// Plugin route registry — populated by companion plugins via registerPluginRoute()
	// and registerCompanionPlugin(); matched by the catch-alls applyPluginRoutes()
	// installs. See PluginRouteRegistry.h.
	PluginRouteRegistry m_pluginRegistry;
	void refreshCapabilitiesIfRunning();
	bool registerPluginRouteImpl(const QString& method, const QString& path,
	                             QObject* receiver, const QString& slotName,
	                             const QString& pluginName);
	QPointer<QObject>  m_pRouteSelfTest;         // see setPluginRouteSelfTest()

	QByteArray         m_serverInstanceId;       // see serverInstanceId()
	mutable QAtomicInt m_sceneRevision;          // see sceneRevision()
	IdempotencyCache   m_idempotency;            // Idempotency-Key replay records (cleared per run)

	QByteArray         m_capabilitiesSnapshot;   // see capabilitiesSnapshot()
	// Image extensions Qt can decode, read on the main thread before the HTTP
	// server starts and read-only while it runs (thumbnail_supported, 422s).
	QStringList        m_thumbnailExtensions;
	ArtifactThumbnail::Cache m_thumbnailCache;   // encoded thumbnails, LRU, mutex-protected
	mutable QMutex     m_capabilitiesMutex;

	AsyncRequestManager*  m_pAsyncMgr;
	QTimer*               m_pCleanupTimer;    // Fires every 5 min to purge TTL-expired requests
	// DzProgress state for HTTP workers (yau7.2.3): DzProgress APIs are
	// main-thread only, so a timer samples them; workers read only this.
	enum ProgressBusy { ProgressIdle = 0, ProgressForeground = 1, ProgressBackground = 2 };
	QTimer*               m_pProgressPollTimer;
	std::atomic<int>      m_progressBusy;
	// Monotonic GUI-thread heartbeat (steady_clock ms) & modal snapshot.
	// Written on the main thread by pollProgressBusy(); read on HTTP workers.
	std::atomic<long long> m_lastGuiTickMs;
	std::atomic<bool>      m_modalBlocked;
	QPointer<QWidget>      m_pActiveModal;
	mutable QMutex         m_modalMutex;
	ModalSnapshot          m_modalSnapshot;
	SceneEventBroker*     m_pEventBroker;     // SSE scene-change notification broker
	RenderProgressBroker* m_pRenderProgress;  // SSE render progress notification broker

	// ── Middleware chains (created in setupRoutes) ────────────────────────────
	// Every authenticated route uses exactly one of these two chains, so the IP
	// whitelist always runs before auth (tests/test_route_security.py checks this).
	std::unique_ptr<MiddlewareChain> m_pWriteChain;  // IP + rate + body_size + auth (POST/DELETE)
	std::unique_ptr<MiddlewareChain> m_pReadChain;   // IP + auth (GET polling / SSE streams)

	// ── Request handlers (created in setupRoutes) ─────────────────────────────
	std::unique_ptr<StatusHandler>        m_pStatusHandler;
	std::unique_ptr<HealthHandler>        m_pHealthHandler;
	std::unique_ptr<MetricsHandler>       m_pMetricsHandler;
	std::unique_ptr<CapabilitiesHandler>  m_pCapabilitiesHandler;
	std::unique_ptr<ExecuteScriptHandler> m_pExecuteHandler;
	std::unique_ptr<ScriptRegisterHandler> m_pRegisterHandler;
	std::unique_ptr<ScriptListHandler>    m_pScriptListHandler;
	std::unique_ptr<ScriptDeleteHandler>  m_pScriptDeleteHandler;
	std::unique_ptr<ScriptExecuteHandler> m_pScriptExecHandler;
	std::unique_ptr<AsyncExecuteHandler>  m_pAsyncExecHandler;
	std::unique_ptr<AsyncScriptHandler>   m_pAsyncScriptHandler;
	std::unique_ptr<AsyncStatusHandler>   m_pAsyncStatusHandler;
	std::unique_ptr<AsyncResultHandler>   m_pAsyncResultHandler;
	std::unique_ptr<AsyncCancelHandler>   m_pAsyncCancelHandler;
	std::unique_ptr<AsyncListHandler>     m_pAsyncListHandler;
	std::unique_ptr<RenderHandler>          m_pRenderHandler;
	std::unique_ptr<RenderBatchHandler>     m_pRenderBatchHandler;
	std::unique_ptr<RenderAnimationHandler> m_pRenderAnimationHandler;
	std::unique_ptr<RenderCancelHandler>    m_pRenderCancelHandler;
	std::unique_ptr<SaveCopyHandler>      m_pSaveCopyHandler;
	std::unique_ptr<DialogHandler>        m_pDialogHandler;
	std::unique_ptr<DialogRespondHandler> m_pDialogRespondHandler;
	std::unique_ptr<DialogRulesHandler> m_pDialogRulesHandler;
	std::unique_ptr<DialogRuleWriteHandler> m_pDialogRuleAddHandler;
	std::unique_ptr<DialogRuleWriteHandler> m_pDialogRuleRemoveHandler;
	std::unique_ptr<GeometryFramesHandler> m_pGeometryFramesHandler;  // fork: GeometryExport.h

	// UI widgets
	QLineEdit*   m_pHostEdit;
	QSpinBox*    m_pPortSpin;
	QSpinBox*    m_pQueueTimeoutSpin;
	QPushButton* m_pStartBtn;
	QPushButton* m_pStopBtn;
	QLabel*      m_pStatusLabel;
	QLabel*      m_pActiveRequestsLabel;
	QLabel*      m_pEventClientsLabel;
	QTextEdit*   m_pLogView;
	QPushButton* m_pClearLogBtn;

	// Authentication UI
	QCheckBox*   m_pAuthEnabledCheck;
	QLineEdit*   m_pTokenEdit;
	QPushButton* m_pCopyTokenBtn;
	QPushButton* m_pRegenTokenBtn;
	QCheckBox*   m_pAutoStartCheck;

	// IP Whitelist UI
	QCheckBox*   m_pIpWhitelistCheck;
	QLineEdit*   m_pIpWhitelistEdit;

	// Artifact roots UI
	QCheckBox*   m_pArtifactRootsCheck;
	QLineEdit*   m_pArtifactRootsEdit;

	// Rate Limiting UI
	QCheckBox*   m_pRateLimitCheck;
	// Dialog Rules group (dhu.2). Built after loadSettings(); null before buildUi().
	QCheckBox*   m_pDialogAutoDismissCheck = nullptr;
	QListWidget* m_pDialogRulesList = nullptr;
	QPushButton* m_pDialogRuleRemoveBtn = nullptr;
	QSpinBox*    m_pRateLimitMaxSpin;
	QSpinBox*    m_pRateLimitWindowSpin;

	// Advanced Limits UI
	QSpinBox*    m_pMaxConcurrentSpin;
	QSpinBox*    m_pMaxBodySizeSpin;
	QSpinBox*    m_pMaxScriptLengthSpin;
	QSpinBox*    m_pStaleTimeoutSpin;
};
