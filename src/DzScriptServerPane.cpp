// DzScriptServerPane: construction, server start/stop, print() capture,
// health/metrics/capabilities, main-thread busy state and scene I/O.
//
// The other pane members live by concern (W21 split):
//   PaneUi.cpp            widgets, settings load/save, UI slots, log view
//   HttpJobRoute.cpp      httplib <-> HttpContext, runJobRoute(), runSyncJobRoute()
//   PaneRoutes.cpp        setupRoutes() route table, artifact thumbnails
//   PluginRouteBridge.cpp companion-plugin registration and catch-all routes
//   ScriptJobs.cpp        execute/registry/async handlers, async queue drain
//   RenderJobs.cpp        render / render batch / animation submission
//   RenderScriptBuilder.* DazScript generated for render jobs (no pane state)
// PaneInternal.h holds the includes and helpers they share.
#include "PaneInternal.h"

// ─── DzScript execution ────────────────────────────────────────────────────────
// Contract and SDK4/SDK6 differences: see ScriptRunResult in PaneInternal.h.
ScriptRunResult runDazScript(
	DzScript* script,
	const QVariantMap& argsMap,
	const QString& scriptFilename)
{
	// Hold back main-thread calls the script's event pumping would otherwise
	// run nested inside it (daz-script-server-29gd).
	MainThreadCall::ScriptScope scriptScope;
	ScriptRunResult r;
#if DAZ_SDK_MAJOR_VERSION >= 6
	// On SDK6, evaluate() (needed for a usable completion value — see above)
	// does not route print() through any dzApp signal at all, unlike
	// execute() (verified empirically: print() text reaches DAZ Studio's own
	// log via execute(), but not via evaluate()). So print() itself is
	// shimmed as a local JS function that appends to an array, and the whole
	// thing — result, captured output, and any caught error — comes back as
	// one JSON blob. This also sidesteps QJSValue::isError(), which only
	// recognizes actual Error objects: a bare `throw "string"` would
	// otherwise be missed and misreported as success.
	QVariantList argsList;
	argsList << QVariant(argsMap);
	QString argsJson = QString::fromStdString(JsonStd::variantToJson(QVariant(argsList)));
	// evaluate() runs the wrapper as anonymous source on SDK6, so the engine's
	// built-in getScriptFileName() sees no filename even after loadFromFile().
	// Carry the request's explicit filename into the evaluated program. Do not
	// read it back from the reused DzScript instance: the SDK does not document
	// whether clear() resets a filename retained by a preceding file-backed job.
	// This also keeps file-backed scripts' relative-loader helpers working while
	// guaranteeing that an inline job reports an empty filename.
	QString filenameJson = QString::fromStdString(
		JsonStd::variantToJson(QVariant(scriptFilename)));
	QString codeLiteral = QString::fromStdString(
		"\"" + JsonStd::escape(JsonStd::qstrToStd(script->getCode())) + "\"");
	QString shimmed = QString(
		"var __dss_output = [];\n"
		"function print(msg) { __dss_output.push(String(msg)); }\n"
		"function getArguments(){ return %1; }\n"
		"function getScriptFileName(){ return %2; }\n"
		"var __dss_result = null, __dss_error = null, __dss_errorLine = 0;\n"
		"try {\n"
		"  __dss_result = eval(%3);\n"
		"} catch (e) {\n"
		"  __dss_error = (e && e.message !== undefined) ? String(e.message) : String(e);\n"
		"  __dss_errorLine = (e && e.lineNumber) ? e.lineNumber : 0;\n"
		"}\n"
		"JSON.stringify({ result: __dss_result, output: __dss_output, "
		"error: __dss_error, errorLine: __dss_errorLine });"
	).arg(argsJson, filenameJson, codeLiteral);

	QJSValue evalResult = script->evaluate(shimmed);
	if (evalResult.isError()) {
		// Our own wrapper failed to parse/run — a bug in the shim above,
		// not the user's script (that path is caught by the try/catch).
		r.errorMessage = evalResult.toString();
		r.errorLine    = evalResult.property("lineNumber").toInt();
	} else {
		QJsonDocument doc = QJsonDocument::fromJson(evalResult.toString().toUtf8());
		QJsonObject   obj = doc.object();
		for (const QJsonValue& v : obj.value("output").toArray())
			r.output << v.toString();

		QJsonValue errVal = obj.value("error");
		if (errVal.isNull() || errVal.isUndefined()) {
			r.success = true;
			r.result  = obj.value("result").toVariant();
		} else {
			r.errorMessage = errVal.toString();
			r.errorLine    = obj.value("errorLine").toInt();
		}
	}
#else
	// Avoid execute(args) -> DzScriptContext::setArgs(), which corrupts
	// dzcore's heap when called repeatedly on a reused DzScript/context
	// (verified via live debugger: ntdll!RtlFreeHeap -> MSVCR100!free ->
	// dzcore!DzScriptContext::setArgs -> DzScript::doExecute ->
	// DzScript::execute, triggered by the persistent-instance reuse pattern
	// below). Inject args via a getArguments() shim instead — same technique
	// as the SDK6 path above — and call the no-arg execute() overload, which
	// never touches DzScriptContext::setArgs at all.
	QVariantList argsList;
	argsList << QVariant(argsMap);
	QString argsJson = QString::fromStdString(JsonStd::variantToJson(QVariant(argsList)));
	QString filenameJson = QString::fromStdString(
		JsonStd::variantToJson(QVariant(scriptFilename)));
	QString shimmed = QString(
		"function getArguments(){ return %1; }\n"
		"function getScriptFileName(){ return %2; }\n%3")
		.arg(argsJson, filenameJson, script->getCode());
	script->setCode(shimmed);
	if (script->execute()) {
		r.success = true;
		r.result  = script->result();
	} else {
		r.errorMessage = script->errorMessage();
		r.errorLine    = script->errorLine();
	}
#endif
	return r;
}

// ─── ServerListenThread ───────────────────────────────────────────────────────
// Defined here (not in the header) to keep httplib contained in this .cpp.

class ServerListenThread : public QThread {
public:
	ServerListenThread(httplib::Server* pServer,
	                   const std::string& host, int port,
	                   QObject* parent = nullptr)
		: QThread(parent), m_pServer(pServer), m_sHost(host), m_nPort(port) {}
	static void msSleep(unsigned long ms) { QThread::msleep(ms); }
protected:
	void run() override { m_pServer->listen(m_sHost.c_str(), m_nPort); }
private:
	httplib::Server* m_pServer;
	std::string      m_sHost;
	int              m_nPort;
};

// ─── DzScriptServerPane ───────────────────────────────────────────────────────

DzScriptServerPane::DzScriptServerPane()
	: DzPane("Daz Script Server")
	, m_pServer(nullptr)
	, m_pServerThread(nullptr)
	, m_nPort(ServerSettings().port)
	, m_sHost("127.0.0.1")
	, m_bRunning(false)
	, m_bCapturingLog(false)
	, m_nQueueTimeoutSec(ServerSettings().queueTimeoutSec)
	, m_nActiveRequests(0)
	, m_bAutoStart(false)
	, m_nMaxConcurrentRequests(ServerConfig::DEFAULT_MAX_CONCURRENT_REQUESTS)
	, m_nMaxBodySizeMB(ServerConfig::DEFAULT_MAX_BODY_SIZE_MB)
	, m_nMaxScriptLengthKB(ServerConfig::DEFAULT_MAX_SCRIPT_LENGTH_KB)
	, m_nStaleJobTimeoutMin(ServerConfig::ASYNC_STALE_RUNNING_TIMEOUT_MIN)
	, m_rateLimiter(ServerConfig::DEFAULT_RATE_LIMIT_MAX, ServerConfig::DEFAULT_RATE_LIMIT_WINDOW)
	, m_pAsyncMgr(nullptr)
	, m_pCleanupTimer(nullptr)
	, m_pProgressPollTimer(nullptr)
	, m_progressBusy(ProgressIdle)
	, m_lastGuiTickMs(0)
	, m_modalBlocked(false)
	, m_pEventBroker(nullptr)
	, m_pRenderProgress(nullptr)
	, m_pEventClientsLabel(nullptr)
	, m_pLogView(nullptr)
	, m_pPersistentScript(nullptr)
{
	// HttpResult crosses threads in queued calls (MainThreadCall, plugin slots).
	qRegisterMetaType<HttpResult>("HttpResult");

	// m_pPersistentScript is lazily created on first use (see
	// ensurePersistentScript()) rather than here — this constructor runs very
	// early during DAZ Studio startup (panes get restored before the app is
	// fully initialized), and DzScript may depend on subsystems that aren't
	// ready yet at this point.

	// Load settings and token
	loadSettings();

	// m_pLogView doesn't exist yet (appendLog() would drop these), so the
	// messages — including a crypto-API failure — are logged after updateUI().
	QStringList tokenMsgs;
	m_auth.loadOrGenerateToken(tokenMsgs);

	// ── Async request manager ─────────────────────────────────────────────────
	// Pass 'this' so AsyncRequestManager can invoke processNextAsyncRequest()
	// and killRenderOnMainThread() via QMetaObject::invokeMethod internally.
	m_pAsyncMgr = new AsyncRequestManager(this);

	// ── Async cleanup timer ───────────────────────────────────────────────────
	// Created here so it lives on the main thread (correct for QTimer).
	// Started in startServer(), stopped in stopServer().
	m_pCleanupTimer = new QTimer(this);
	connect(m_pCleanupTimer, SIGNAL(timeout()), this, SLOT(cleanupExpiredRequests()));
	m_pProgressPollTimer = new QTimer(this);
	connect(m_pProgressPollTimer, SIGNAL(timeout()), this, SLOT(pollProgressBusy()));

	buildUi();
	updateUI();

	for (const QString& msg : tokenMsgs)
		appendLog(msg);

	// Register this pane on the application object so companion plugins can find
	// it without walking the widget tree (which may fail across DLL boundaries).
	// Bridge plugins look up: qApp->property("DzScriptServerPane").value<QObject*>()
	if (QCoreApplication::instance()) {
		QCoreApplication::instance()->setProperty("DzScriptServerPane",
		                                          QVariant::fromValue<QObject*>(this));
		appendLog("[INFO] DzScriptServerPane registered on qApp for companion plugin discovery.");
	} else {
		appendLog("[WARN] QCoreApplication not available — companion plugins may not find this pane.");
	}

	// Auto-start server if enabled
	if (m_bAutoStart) {
		appendLog("[INFO] Auto-starting server...");
		startServer();
	}
}

DzScriptServerPane::~DzScriptServerPane()
{
	if (QCoreApplication::instance())
		QCoreApplication::instance()->setProperty("DzScriptServerPane", QVariant());
	// Close first so a worker that has not reached the pane yet never will,
	// and so long polls end even if the server was not running.
	if (m_run)
		m_run->close();
	stopServer();
	// A join timeout leaves the listener draining. Give it one more bounded
	// wait, delivering events so workers blocked on the main thread can finish.
	if (m_pServerThread || (m_run && !m_run->isIdle())) {
		QElapsedTimer timer;
		timer.start();
		while ((m_pServerThread && !m_pServerThread->isFinished()
		        || (m_run && !m_run->isIdle()))
		       && timer.elapsed() < ServerConfig::SERVER_THREAD_STOP_TIMEOUT_MS)
			QCoreApplication::processEvents(QEventLoop::ExcludeUserInputEvents, 50);
		if (m_pServerThread && m_pServerThread->isFinished())
			releaseDrainedServer();
	}
	saveSettings();
	if (m_pServerThread || (m_run && !m_run->isIdle())) {
		// Last resort: a worker is stuck past the bounded wait and may yet call
		// into the async manager or this pane, so leak the async manager (and
		// the server state) rather than free memory a thread is using. Normal
		// stop, restart and disposal never reach this: the run is closed, long
		// polls end, and the wait above sees the run go idle.
		m_pAsyncMgr = nullptr;
	} else {
		// Not a QObject child: delete it ourselves, after stopServer() has
		// cancelled its jobs and no HTTP worker can reach it.
		delete m_pAsyncMgr;
		m_pAsyncMgr = nullptr;
	}
	DzScriptDeleter::cleanup(m_pPersistentScript);
}

DzScript* DzScriptServerPane::ensurePersistentScript()
{
	if (!m_pPersistentScript) {
		m_pPersistentScript = new DzScript("DazScriptServer");
		m_pPersistentScript->setReuseInterpreter(true);
	}
	return m_pPersistentScript;
}

// ─── Start / Stop ─────────────────────────────────────────────────────────────

void DzScriptServerPane::onStartClicked()
{
	m_nPort = m_pPortSpin->value();
	m_sHost = m_pHostEdit->text();
	m_nQueueTimeoutSec = m_pQueueTimeoutSpin->value();

	// Capture advanced limit settings
	m_nMaxConcurrentRequests = m_pMaxConcurrentSpin->value();
	m_nMaxBodySizeMB = m_pMaxBodySizeSpin->value();
	m_nMaxScriptLengthKB = m_pMaxScriptLengthSpin->value();

	// Capture IP whitelist settings
	m_ipWhitelist.setEnabled(m_pIpWhitelistCheck->isChecked());
	m_ipWhitelist.setWhitelist(m_pIpWhitelistEdit->text());

	// Capture artifact folder settings (resolved in startServer())
	m_artifactRoots.setEnabled(m_pArtifactRootsCheck->isChecked());
	m_artifactRoots.configure(m_pArtifactRootsEdit->text());

	// Capture rate limit settings
	m_rateLimiter.setEnabled(m_pRateLimitCheck->isChecked());
	m_rateLimiter.configure(m_pRateLimitMaxSpin->value(), m_pRateLimitWindowSpin->value());

	saveSettings();
	startServer();
}

void DzScriptServerPane::onStopClicked()
{
	stopServer();
}

void DzScriptServerPane::startServer()
{
	// m_pServerThread is non-null while teardownServer() is joining it (it
	// pumps events, so a queued start could otherwise run mid-teardown).
	if (m_bRunning)
		return;
	if (m_pServerThread) {
		appendLog("[WARN] The previous server is still draining; Start is refused until it "
		          "logs 'finished draining'.");
		return;
	}

	// ── Fail-fast: verify critical startup requirements ──────────────────────
	//
	// Refuse to start if any critical component cannot be initialised safely.
	// Each check logs a detailed error and shows a dialog before returning.

	// 1. DAZ SDK availability
	if (!dzApp) {
		appendLog("[CRITICAL] Cannot start server: DAZ Studio application object is not available.");
		QMessageBox::critical(this, tr("Startup Error"),
			tr("Cannot start server: DAZ Studio application object (dzApp) is null.\n\n"
			   "This should not happen in a normal plugin context. "
			   "Try restarting DAZ Studio."));
		return;
	}

	// 2. Crypto / token availability
	if (m_auth.isEnabled() && (m_auth.getToken().isEmpty() || m_auth.getToken().length() < 32)) {
		appendLog("[CRITICAL] Cannot start server: No valid API token available. "
		          "The cryptographic RNG may have failed during plugin initialisation.");
		QMessageBox::critical(this, tr("Security Error"),
			tr("Cannot start server without a valid API token.\n\n"
			   "The cryptographic random number generator failed to produce a secure token. "
			   "This may indicate a system security configuration issue.\n\n"
			   "Try disabling authentication temporarily, or check system logs for errors."));
		return;
	}

	// 3. Token file directory writability
	{
		QString tokenPath = AuthenticationService::getTokenFilePath();
		QFileInfo tokenDir(tokenPath);
		QString   dirPath = tokenDir.absolutePath();
		QFile     probe(dirPath + "/.dzsrv_probe");
		if (!probe.open(QIODevice::WriteOnly)) {
			appendLog(QString("[WARN] Token file directory may not be writable: %1 — "
			                  "token persistence may fail").arg(dirPath));
			// Non-fatal: server can still run; token was already loaded into memory.
		} else {
			probe.close();
			probe.remove();
		}
	}

	// 4. Artifact trust boundary: resolve the allowed folders now, so a folder
	//    created since the settings were loaded counts, and log what applies.
	{
		QStringList warnings;
		m_artifactRoots.configure(m_artifactRoots.rawList(), &warnings);
		const QString deniedDir = QFileInfo(AuthenticationService::getTokenFilePath()).absolutePath();
		if (!m_artifactRoots.setDeniedDir(deniedDir))
			appendLog(QString("[WARN] Could not resolve %1; artifact downloads re-check it per request and are refused while it exists unresolved").arg(deniedDir));
		for (const QString& w : warnings)
			appendLog(QString("[WARN] %1").arg(w));
		if (m_artifactRoots.isEnabled())
			appendLog(QString("[INFO] Artifact folders: %1").arg(m_artifactRoots.effectiveRoots().join("; ")));
		else
			appendLog("[WARN] Artifact folder restriction disabled - any declared output can be served (~/.daz3d still refused)");
	}

	m_pServer = new httplib::Server();
	m_pServer->set_read_timeout(ServerConfig::HTTP_READ_TIMEOUT_SEC, 0);
	// SSE connections are long-lived; the write timeout must exceed the
	// keepalive / pop timeout (ServerConfig static_asserts it).
	m_pServer->set_write_timeout(ServerConfig::HTTP_WRITE_TIMEOUT_SEC, 0);

	// Cap request bodies while httplib is still reading them. Without this,
	// httplib buffers up to its 100 MB compile-time default on every route before
	// any middleware runs. The spin box is disabled while the server is running,
	// so the value can't change under the worker threads.
	const size_t maxBodyBytes = ServerConfig::mbToBytes(m_nMaxBodySizeMB);
	m_pServer->set_payload_max_length(maxBodyBytes);

	// New identity for this run. Jobs and idempotency records from an earlier
	// run are not resumable, and the changed ID is how clients find that out.
	{
		QString hex = SecureRandom::generateHexToken(8);
		if (hex.isEmpty())
			hex = QUuid::createUuid().toString().mid(1, 8) + QUuid::createUuid().toString().mid(1, 8);
		m_serverInstanceId = ("srv-" + hex).toLatin1();
	}
	m_sceneRevision.fetchAndStoreOrdered(0);
	m_idempotency.clear();
	// QImageReader is QtGui: list the decodable formats here, on the main
	// thread, before any HTTP worker exists.
	m_thumbnailExtensions = ArtifactThumbnail::readableExtensions();
	m_thumbnailCache.clear();
	m_pAsyncMgr->setServerInstanceId(QString::fromLatin1(m_serverInstanceId));

	// Every error response carries the JSON error envelope. httplib produces
	// some errors itself with an empty body (413 at the payload cap, 400 for a
	// malformed request, 500 for an exception escaping a handler); fill those
	// in. Bodies a handler already wrote are left alone.
	const int maxBodyMB = m_nMaxBodySizeMB;
	m_pServer->set_error_handler(
		[maxBodyMB, maxBodyBytes](const httplib::Request&, httplib::Response& res) {
			if (!res.body.empty())
				return httplib::Server::HandlerResponse::Unhandled;
			std::string body;
			if (res.status == 413) {
				const std::string detail =
					"Body exceeds the maximum of " + std::to_string(maxBodyMB) +
					" MB (" + std::to_string(maxBodyBytes) + " bytes)";
				body = ErrorResponse::build(ErrorCode::BODY_TOO_LARGE, detail);
			} else if (res.status == 404) {
				body = ErrorResponse::build(ErrorCode::ROUTE_NOT_FOUND);
			} else if (res.status == 503) {
				body = ErrorResponse::build(ErrorCode::SERVER_UNAVAILABLE);
			} else if (res.status >= 500) {
				body = ErrorResponse::build(ErrorCode::INTERNAL_ERROR);
			} else {
				body = ErrorResponse::build(ErrorCode::BAD_REQUEST,
					"HTTP " + std::to_string(res.status));
			}
			res.set_content(body, "application/json");
			return httplib::Server::HandlerResponse::Handled;
		});

	// Identity headers on every response, including errors from middleware.
	// X-Correlation-Id is echoed when the client sent a valid one; job routes
	// set it themselves (with a generated ID when the client sent none).
	const std::string instanceIdHeader(m_serverInstanceId.constData(), m_serverInstanceId.size());
	m_pServer->set_post_routing_handler(
		[instanceIdHeader](const httplib::Request& req, httplib::Response& res) {
			res.set_header("X-Server-Instance-Id", instanceIdHeader);
			if (!res.has_header("X-Correlation-Id")) {
				const std::string corr = req.get_header_value("X-Correlation-Id");
				if (IdempotencyCache::isValidKey(stdToQBA(corr)))
					res.set_header("X-Correlation-Id", corr);
			}
		});

	// Limit concurrent connections to prevent resource exhaustion
	// cpp-httplib spawns a thread per request; limit keep-alive to reduce thread buildup
	m_pServer->set_keep_alive_max_count(ServerConfig::HTTP_KEEP_ALIVE_MAX_COUNT);
	m_pServer->set_keep_alive_timeout(ServerConfig::HTTP_KEEP_ALIVE_TIMEOUT_SEC);

	// Listening-socket options (W9). On Windows SO_REUSEADDR lets another
	// local process bind the same address/port while we listen and steal
	// connections (tokens included), so take the port exclusively instead;
	// Windows has no TIME_WAIT rebind problem to work around. On POSIX,
	// SO_REUSEADDR only allows rebinding over TIME_WAIT and cannot be used to
	// hijack an active listener, so keep it for fast restarts.
	m_pServer->set_socket_options([](socket_t sock) {
		int yes = 1;
#ifdef _WIN32
		setsockopt(sock, SOL_SOCKET, SO_EXCLUSIVEADDRUSE, (char*)&yes, sizeof(yes));
#else
		setsockopt(sock, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof(yes));
#endif
		return 0;
	});

	m_run = std::make_shared<ServerRunState>();
	setupRoutes();

	m_hostUtf8 = m_sHost.toUtf8();
	m_pServerThread = new ServerListenThread(
		m_pServer,
		std::string(m_hostUtf8.constData()),
		m_nPort,
		nullptr);   // no Qt parent: ~DzScriptServerPane must not delete a still-running QThread

	// Check if port is available before starting
	if (!m_pServer->is_valid()) {
		appendLog(QString("[ERROR] Failed to initialize server: Socket creation failed. Check system resources and network configuration."));
		delete m_pServer;
		m_pServer = nullptr;
		delete m_pServerThread;
		m_pServerThread = nullptr;
		return;
	}

	// SSE routes dereference both brokers on worker threads, so they must
	// exist before the listen thread accepts its first connection.
	m_pEventBroker = new SceneEventBroker(this);
	m_pEventBroker->setRevisionCounter(&m_sceneRevision);
	m_pEventBroker->start();

	m_pRenderProgress = new RenderProgressBroker();

	m_pServerThread->start();

	ServerListenThread::msSleep(ServerConfig::SERVER_BIND_WAIT_MS);

	// Check if server bound successfully
	if (!m_pServer->is_running()) {
		appendLog(QString("[ERROR] Failed to bind to %1:%2 - Port is already in use by another application. Try a different port or stop the conflicting service.")
			.arg(m_sHost).arg(m_nPort));
		// listen() may still be running on the thread: stop and join it
		// before freeing the server it uses.
		teardownServer();
		return;
	}

	m_bRunning = true;

	// Prime the snapshot GET /capabilities serves while the main thread is busy.
	refreshCapabilitiesSnapshot();

	updateUI();
	appendLog(QString("[%1] Server started on %2:%3 (queue timeout: %4s)")
		.arg(QDateTime::currentDateTime().toString("HH:mm:ss"))
		.arg(m_sHost)
		.arg(m_nPort)
		.arg(m_nQueueTimeoutSec));

	m_pCleanupTimer->start(ServerConfig::ASYNC_CLEANUP_INTERVAL_MIN * 60 * 1000);
	pollProgressBusy();
	m_pProgressPollTimer->start(ServerConfig::PROGRESS_POLL_INTERVAL_MS);
}

void DzScriptServerPane::teardownServer()
{
	// 0. Close the run: new requests get 503 and long polls / main-thread waits
	//    end at their next check instead of holding the join below.
	if (m_run)
		m_run->close();

	// 1. Stop the event and progress brokers: unblocks all SSE pop() calls so
	//    content-provider callbacks drain quickly before the server is torn down.
	//    Not deleted yet: SSE resource-releaser lambdas hold raw pointers to them.
	if (m_pRenderProgress)
		m_pRenderProgress->stopAll();
	m_irayTails.clear();
	if (m_pEventBroker)
		m_pEventBroker->stop();

	// 2. Close the listening socket and flag shutdown, so listen() returns and
	//    chunked write loops exit. m_pServer stays alive: run() still uses it.
	if (m_pServer)
		m_pServer->stop();

	// 3. Join the listen thread. httplib joins every request-handler thread
	//    before listen() returns. Handlers may be waiting on a MainThreadCall
	//    posted to this (main) thread, so keep delivering non-input events
	//    while waiting, or they could only finish by timing out.
	bool joined = true;
	if (m_pServerThread) {
		QElapsedTimer timer;
		timer.start();
		while (!m_pServerThread->wait(50)) {
			if (timer.elapsed() >= ServerConfig::SERVER_THREAD_STOP_TIMEOUT_MS) {
				joined = false;
				break;
			}
			QCoreApplication::processEvents(QEventLoop::ExcludeUserInputEvents, 50);
		}
	}

	if (!joined) {
		// terminate() would kill a thread that may hold locks (undefined
		// behaviour), and freeing the server or brokers now would pull them out
		// from under handlers that are still running. Keep ownership of all of
		// it: startServer() refuses to run while m_pServerThread is set, and
		// reapDrainedServer() frees everything once the thread finally exits.
		appendLog("[WARN] Server thread did not stop within the timeout; it is still "
		          "draining. Start is blocked until it exits.");
		scheduleDrainReap();
		return;
	}

	releaseDrainedServer();
}

void DzScriptServerPane::scheduleDrainReap()
{
	QTimer::singleShot(1000, this, SLOT(reapDrainedServer()));
}

void DzScriptServerPane::reapDrainedServer()
{
	if (!m_pServerThread)
		return;
	if (!m_pServerThread->isFinished()) {
		scheduleDrainReap();
		return;
	}
	releaseDrainedServer();
	appendLog("Server thread finished draining; a new server can be started.");
}

void DzScriptServerPane::releaseDrainedServer()
{
	// run() has returned and every handler thread is joined: free it all.
	delete m_pServerThread;
	m_pServerThread = nullptr;
	delete m_pServer;
	m_pServer = nullptr;
	delete m_pRenderProgress;
	m_pRenderProgress = nullptr;
	delete m_pEventBroker;
	m_pEventBroker = nullptr;
}

void DzScriptServerPane::stopServer()
{
	if (!m_bRunning)
		return;

	// Stop async cleanup timer
	m_pCleanupTimer->stop();
	m_pProgressPollTimer->stop();
	m_progressBusy.store(ProgressIdle);
	m_lastGuiTickMs.store(0);
	m_pActiveModal = nullptr;
	{
		QMutexLocker lock(&m_modalMutex);
		m_modalSnapshot = ModalSnapshot();
	}
	m_modalBlocked.store(false);
	m_pendingDismiss = PendingDismiss();   // a click queued before the stop must not run

	teardownServer();

	// Clear rate limit state
	m_rateLimiter.reset();

	// Mark any queued/running async requests as cancelled, then stop the cleanup timer.
	m_pAsyncMgr->cancelAllPending("Server stopped");
	m_pCleanupTimer->stop();

	m_bRunning = false;
	m_metrics.saveToSettings();
	updateUI();
	updateActiveRequestsLabel();
	updateEventClientsLabel();
	appendLog("Server stopped.");
}

void DzScriptServerPane::handleMainThreadCall(qulonglong call)
{
	MainThreadCall::runOnMainThread(this,
		reinterpret_cast<MainThreadCall::Call*>(static_cast<quintptr>(call)));
}

// ─────────────────────────────────────────────────────────────────────────────

void DzScriptServerPane::onMessagePosted(const QString& msg)
{
	if (!m_bCapturingLog)
		return;

	// Limit captured output to prevent memory exhaustion from excessive print() calls
	if (m_capturedLogLines.size() < ServerConfig::MAX_CAPTURED_LINES) {
		m_capturedLogLines.append(msg);
	} else if (m_capturedLogLines.size() == ServerConfig::MAX_CAPTURED_LINES) {
		// Add a warning message once when limit is reached
		m_capturedLogLines.append(
			QString("[WARNING] Output truncated: maximum %1 lines captured")
				.arg(ServerConfig::MAX_CAPTURED_LINES));
	}
	// Silently discard additional lines beyond limit

	// Frame-boundary progress for animation renders: buildAnimationRenderScript()
	// prints "[DAZPY_FRAME] n/total" right before each frame's doRender() call.
	// Iray itself exposes no per-percent progress signal (see
	// RenderProgressBroker.h), so this print-marker is the only real progress
	// source available; only intercept it while a render is actually running.
	if (!m_sCurrentRenderId.isEmpty()) {
		static const QtCompat::WholeMatch frameRx("\\[DAZPY_FRAME\\] (\\d+)/(\\d+)");
		QStringList frameCaps;
		if (frameRx.match(msg, &frameCaps)) {
			int frame = frameCaps.value(1).toInt();
			int total = frameCaps.value(2).toInt();
			if (total > 0) {
				if (m_pRenderProgress)
					m_pRenderProgress->notifyProgress(m_sCurrentRenderId, frame, total);
				if (m_pAsyncMgr)
					m_pAsyncMgr->updateFrameProgress(m_sCurrentRenderId, frame, total);
			}
		}
	}

	// Any printed line from an async job is a sign of life (last_activity_at).
	// Studio 4 only: Studio 6 shims print() into an array (runDazScript), so
	// this slot doesn't see job output there; report-file writes cover it.
	if (m_pAsyncMgr)
		m_pAsyncMgr->touchCurrent();
}

// ─── JSON helpers (main thread only) ─────────────────────────────────────────

QString DzScriptServerPane::buildResponseJson(bool success,
                                              const QVariant& result,
                                              const QStringList& output,
                                              const QVariant& error,
                                              const QString& requestId,
                                              qint64 queueWaitMs,
                                              qint64 execMs)
{
	JsonBuilder json;
	json.startObject();

	json.addMember("success", success);
	json.addMember("result", result);

	// Build output array
	QVariantList outputList;
	for (const QString& line : output)
		outputList.append(QVariant(line));
	json.addMember("output", QVariant(outputList));

	json.addMember("error", error);
	if (!success) {
		// Same error envelope as HTTP-level failures (ErrorResponse).
		json.addMember("error_code", ErrorResponse::codeString(ErrorCode::SCRIPT_ERROR));
		json.addMember("retryable", ErrorResponse::retryable(ErrorCode::SCRIPT_ERROR));
	}

	// Add request ID if provided (for debugging/correlation)
	if (!requestId.isEmpty()) {
		json.addMember("request_id", requestId);
	}

	// dhu.3: tell main-thread contention (queue_wait_ms: request arrival to
	// main-thread start) from script runtime (exec_ms). -1 = not measured.
	if (queueWaitMs >= 0)
		json.addMember("queue_wait_ms", queueWaitMs);
	if (execMs >= 0)
		json.addMember("exec_ms", execMs);

	json.finishObject();
	return json.toString();
}

// ─── Metrics and Monitoring ───────────────────────────────────────────────────

static long long steadyNowMs()
{
	return std::chrono::duration_cast<std::chrono::milliseconds>(
		std::chrono::steady_clock::now().time_since_epoch()).count();
}

static bool isProgressDialogWidget(const QWidget* w)
{
	if (!w) return false;
	if (w->inherits("QProgressDialog")) return true;
	const QMetaObject* mo = w->metaObject();
	if (!mo || !mo->className()) return false;
	return QByteArray(mo->className()).contains("Progress");
}

static std::string truncateUtf8Safe(const std::string& text, size_t maxBytes)
{
	if (text.size() <= maxBytes) return text;
	size_t end = maxBytes;
	while (end > 0 && (static_cast<unsigned char>(text[end]) & 0xC0) == 0x80)
		--end;
	return text.substr(0, end) + "...";
}

static void appendUniqueText(QStringList& out, const QString& raw)
{
	const QString trimmed = raw.trimmed();
	if (!trimmed.isEmpty() && !out.contains(trimmed))
		out << trimmed;
}

// A button's label as the modal snapshot reports it and /dialog/respond
// matches it: trimmed, mnemonic ampersands removed ("&Yes" -> "Yes").
static QString normalizedButtonLabel(const QAbstractButton* button)
{
	QString txt = button->text().trimmed();
	txt.replace("&", "");
	return txt;
}

static DzScriptServerPane::ModalSnapshot extractModalSnapshot(QWidget* modal, long long nowMs)
{
	DzScriptServerPane::ModalSnapshot snap;
	snap.active = true;
	snap.openedAtMs = nowMs;

	const QMetaObject* mo = modal->metaObject();
	snap.className = (mo && mo->className()) ? mo->className() : "";
	snap.title = JsonStd::qstrToStd(modal->windowTitle().trimmed());

	QStringList parts;
	if (const QMessageBox* mb = qobject_cast<const QMessageBox*>(modal)) {
		appendUniqueText(parts, mb->text());
		appendUniqueText(parts, mb->informativeText());
	}

	const QList<QLabel*> labels = modal->findChildren<QLabel*>();
	for (int i = 0; i < labels.size(); ++i) {
		if (labels[i] && labels[i]->isVisibleTo(modal))
			appendUniqueText(parts, labels[i]->text());
	}
	const QList<QTextEdit*> textEdits = modal->findChildren<QTextEdit*>();
	for (int i = 0; i < textEdits.size(); ++i) {
		if (textEdits[i] && textEdits[i]->isVisibleTo(modal))
			appendUniqueText(parts, textEdits[i]->toPlainText());
	}
	const QList<QPlainTextEdit*> plainEdits = modal->findChildren<QPlainTextEdit*>();
	for (int i = 0; i < plainEdits.size(); ++i) {
		if (plainEdits[i] && plainEdits[i]->isVisibleTo(modal))
			appendUniqueText(parts, plainEdits[i]->toPlainText());
	}

	snap.message = truncateUtf8Safe(
		JsonStd::qstrToStd(parts.join("\n")),
		static_cast<size_t>(ServerConfig::MODAL_MESSAGE_MAX_LEN));

	QStringList btnLabels;
	const QList<QAbstractButton*> buttons = modal->findChildren<QAbstractButton*>();
	for (int i = 0; i < buttons.size(); ++i) {
		if (buttons[i] && buttons[i]->isVisibleTo(modal)) {
			const QString txt = normalizedButtonLabel(buttons[i]);
			if (!txt.isEmpty() && !btnLabels.contains(txt)) {
				btnLabels << txt;
				snap.buttons.push_back(JsonStd::qstrToStd(txt));
			}
		}
	}
	return snap;
}

long long DzScriptServerPane::mainThreadStallMs() const
{
	if (!m_bRunning) return 0;
	const long long last = m_lastGuiTickMs.load();
	if (last <= 0) return 0;
	const long long diff = steadyNowMs() - last;
	return diff > 0 ? diff : 0;
}

DzScriptServerPane::ModalSnapshot DzScriptServerPane::modalSnapshot() const
{
	QMutexLocker lock(&m_modalMutex);
	return m_modalSnapshot;
}

static std::string modalObjectJson(const DzScriptServerPane::ModalSnapshot& snap, long long nowMs)
{
	std::string s = "{\"active\":";
	s += snap.active ? "true" : "false";
	s += ",\"class_name\":\"";
	s += JsonStd::escape(snap.className);
	s += "\",\"title\":\"";
	s += JsonStd::escape(snap.title);
	s += "\",\"message\":\"";
	s += JsonStd::escape(snap.message);
	s += "\",\"buttons\":[";
	for (size_t i = 0; i < snap.buttons.size(); ++i) {
		if (i > 0) s += ",";
		s += "\"";
		s += JsonStd::escape(snap.buttons[i]);
		s += "\"";
	}
	const long long dur = (snap.active && snap.openedAtMs > 0)
		? (nowMs - snap.openedAtMs) : 0;
	s += "],\"duration_ms\":";
	s += std::to_string(dur > 0 ? dur : 0);
	s += "}";
	return s;
}

std::string DzScriptServerPane::modalBlockedErrorJson() const
{
	const ModalSnapshot snap = modalSnapshot();
	std::string detail = ErrorResponse::defaultMessage(ErrorCode::MODAL_BLOCKED);
	if (!snap.title.empty())
		detail += ": " + snap.title;

	std::string s = "{\"success\":false,";
	s += ErrorResponse::fields(ErrorCode::MODAL_BLOCKED, detail);
	s += ",\"modal\":";
	s += modalObjectJson(snap, steadyNowMs());
	s += "}";
	return s;
}

std::string DzScriptServerPane::modalJson() const
{
	const ModalSnapshot snap = modalSnapshot();
	if (!snap.active) return "{\"active\":false}";
	return modalObjectJson(snap, steadyNowMs());
}

// The modal dialog /dialog/respond may click: the one pollProgressBusy()
// reports. A progress dialog shown while DzProgress is active is not a prompt
// (cancel a render with POST /render/{id}/cancel instead).
static QWidget* respondableModal()
{
	QWidget* modal = QApplication::activeModalWidget();
	if (modal && (DzBackgroundProgress::isActive() || DzProgress::isActive())
	    && isProgressDialogWidget(modal))
		return nullptr;
	return modal;
}

// The single visible, enabled button labelled `wanted` (same normalization as
// the snapshot's buttons[]), or null with *why saying what's wrong. Hidden
// buttons aren't offered in the snapshot, so they never match. Shared by
// /dialog/respond and auto-dismiss rules.
static QAbstractButton* findDialogButton(QWidget* modal, const QString& wanted, std::string* why)
{
	QList<QAbstractButton*> matches;
	QStringList available;
	const QList<QAbstractButton*> buttons = modal->findChildren<QAbstractButton*>();
	for (int i = 0; i < buttons.size(); ++i) {
		if (!buttons[i] || !buttons[i]->isVisibleTo(modal)) continue;
		const QString label = normalizedButtonLabel(buttons[i]);
		if (label.isEmpty()) continue;
		if (!available.contains(label)) available << label;
		if (label == wanted) matches << buttons[i];
	}
	if (matches.size() == 1 && matches[0]->isEnabled())
		return matches[0];
	if (why) {
		if (matches.isEmpty())
			*why = "no button labelled \"" + JsonStd::qstrToStd(wanted) + "\"";
		else if (matches.size() > 1)
			*why = std::to_string(matches.size()) + " buttons are labelled \""
			     + JsonStd::qstrToStd(wanted) + "\"";
		else
			*why = "button \"" + JsonStd::qstrToStd(wanted) + "\" is disabled";
		*why += "; buttons: " + JsonStd::qstrToStd(available.join(", "));
	}
	return nullptr;
}

HttpResult DzScriptServerPane::handleDialogRespond(const QByteArray& jsonBody, const DialogClickPtr& click)
{
	QVariantMap body;
	std::string parseErrDetail;
	if (!JsonStd::parseObject(jsonBody, body, parseErrDetail))
		return HttpResult(400, stdToQBA(ErrorResponse::build(ErrorCode::INVALID_JSON, parseErrDetail)));

	const QVariant buttonValue = body.value("button");
	if (!buttonValue.isValid() || buttonValue.isNull())
		return HttpResult(400, stdToQBA(ErrorResponse::build(ErrorCode::MISSING_FIELD, "button")));
	if (buttonValue.type() != QVariant::String || buttonValue.toString().trimmed().isEmpty())
		return HttpResult(400, stdToQBA(ErrorResponse::build(ErrorCode::INVALID_FIELD,
			"button must be a non-empty string (a label from the dialog's buttons)")));
	const QString wanted = buttonValue.toString().trimmed();

	const bool checkTitle = body.contains("title") && !body.value("title").isNull();
	if (checkTitle && body.value("title").type() != QVariant::String)
		return HttpResult(400, stdToQBA(ErrorResponse::build(ErrorCode::INVALID_FIELD,
			"title must be a string")));
	const QString expectedTitle = body.value("title").toString().trimmed();

	QPointer<QWidget> modal = respondableModal();
	if (!modal)
		return HttpResult(409, stdToQBA(ErrorResponse::build(ErrorCode::NO_MODAL_DIALOG)));

	const QString title = modal->windowTitle().trimmed();
	if (checkTitle && title != expectedTitle)
		return HttpResult(409, stdToQBA(ErrorResponse::build(ErrorCode::DIALOG_CHANGED,
			"open dialog is titled \"" + JsonStd::qstrToStd(title) + "\"")));

	std::string why;
	if (!findDialogButton(modal, wanted, &why))
		return HttpResult(409, stdToQBA(ErrorResponse::build(ErrorCode::DIALOG_BUTTON_UNAVAILABLE, why)));

	const QMetaObject* mo = modal->metaObject();
	click->dialog    = modal;
	click->wanted    = wanted;
	click->title     = title;
	click->className = QString::fromLatin1((mo && mo->className()) ? mo->className() : "");

	// Click from a fresh event-loop pass, as auto-dismiss does (0d4): a button
	// whose handler opens another modal (exec()) doesn't return until that
	// one closes, so clicking here would hold this request just as long.
	// (Queued slot, not a QTimer functor: Qt4 has no functor singleShot.)
	m_queuedDialogClicks.append(click);
	if (!QMetaObject::invokeMethod(this, "runQueuedDialogClick", Qt::QueuedConnection)) {
		m_queuedDialogClicks.removeAll(click);
		return HttpResult(500, stdToQBA(ErrorResponse::build(ErrorCode::INTERNAL_ERROR,
			"could not queue the click")));
	}
	click->queued = true;
	// Sent only if the worker gives up waiting: the click is queued, but
	// what it did is unknown.
	return dialogClickResult(click, false, false);
}

// The 200 body for a click. returned: the button's handler has returned.
// sampled: the modal state was just re-sampled, so "modal" is GET /dialog's
// object (inactive, the same dialog if the button didn't close it, or a
// nested/next dialog); otherwise null (handleDialogRespond()'s fallback body,
// sent when the click isn't confirmed in time).
HttpResult DzScriptServerPane::dialogClickResult(const DialogClickPtr& click, bool returned,
                                                 bool sampled) const
{
	JsonBuilder jb;
	jb.startObject();
	jb.addMember("success",    true);
	jb.addMember("clicked",    click->wanted);
	jb.addMember("title",      click->title);
	jb.addMember("class_name", click->className);
	jb.addMember("click_returned", returned);
	jb.finishObject();
	std::string out = JsonStd::qstrToStd(jb.toString());
	// Splice "modal" in before the closing brace: modalJson() is already JSON.
	out.erase(out.size() - 1);
	out += ",\"modal\":";
	out += sampled ? modalJson() : std::string("null");
	out += "}";
	return HttpResult(200, stdToQBA(out));
}

void DzScriptServerPane::finishDialogClick(const DialogClickPtr& click, const HttpResult& result)
{
	if (!click->finished.testAndSetOrdered(0, 1)) return;
	// The worker may drop the last reference: leave it nothing GUI-bound.
	click->dialog = nullptr;   // (Qt4 QPointer has no clear())
	click->result = result;
	click->done.release();
}

void DzScriptServerPane::runQueuedDialogClick()
{
	if (m_queuedDialogClicks.isEmpty()) return;
	const DialogClickPtr click = m_queuedDialogClicks.takeFirst();

	// Re-verify: the dialog may have closed or changed (a script, a person,
	// an auto-dismiss rule) since handleDialogRespond() checked it.
	QWidget* modal = click->dialog.data();
	if (!modal || respondableModal() != modal) {
		finishDialogClick(click, HttpResult(409, stdToQBA(ErrorResponse::build(ErrorCode::DIALOG_CHANGED,
			"the dialog closed before the click; nothing was clicked"))));
		return;
	}
	if (modal->windowTitle().trimmed() != click->title) {
		finishDialogClick(click, HttpResult(409, stdToQBA(ErrorResponse::build(ErrorCode::DIALOG_CHANGED,
			"open dialog is now titled \"" + JsonStd::qstrToStd(modal->windowTitle().trimmed()) + "\""))));
		return;
	}
	std::string why;
	QAbstractButton* button = findDialogButton(modal, click->wanted, &why);
	if (!button) {
		finishDialogClick(click, HttpResult(409, stdToQBA(
			ErrorResponse::build(ErrorCode::DIALOG_BUTTON_UNAVAILABLE, why))));
		return;
	}

	// Audit before clicking: the click can run arbitrary code (the dialog's
	// owner resumes once its event loop returns) and may delete the dialog.
	const QString audit = QString("[DIALOG] clicked \"%1\" on \"%2\" (%3)")
		.arg(click->wanted).arg(click->title).arg(click->className);
	appendLog(audit);
	dzApp->log(QString("DazScriptServer: ") + audit);

	// Posted before the click, so it runs in the first event-loop pass after
	// the click is dispatched: inside a nested modal's exec() if the handler
	// opened one (the request is then answered while it stays open), or
	// after this slot returns, when the click is already finished.
	m_dialogClicksInFlight.append(click);
	QMetaObject::invokeMethod(this, "noteDialogClicksDispatched", Qt::QueuedConnection);

	// QDialog/QMessageBox record the result and quit their exec() loop,
	// which returns once this slot is back in that loop.
	button->click();
	m_dialogClicksInFlight.removeAll(click);

	// Re-sample now instead of on the next poll tick: QDialog::done() has
	// already hidden the dialog, so a client reading GET /dialog right after
	// the response must not see it still open (a stale snapshot would also
	// make a follow-up click fail with NO_MODAL_DIALOG). A button that doesn't
	// close its dialog, or a new dialog opened by the click, stays reported.
	sampleModal(steadyNowMs(), DzBackgroundProgress::isActive() || DzProgress::isActive());
	finishDialogClick(click, dialogClickResult(click, true, true));
}

// A click's handler pumped the event loop before returning: it opened a
// nested modal (or shows progress). Answer those requests now, with the
// modal state as it is (the nested dialog, which another /dialog/respond can
// click). Clicks already answered are skipped.
void DzScriptServerPane::noteDialogClicksDispatched()
{
	if (m_dialogClicksInFlight.isEmpty()) return;
	sampleModal(steadyNowMs(), DzBackgroundProgress::isActive() || DzProgress::isActive());
	const QList<DialogClickPtr> inFlight = m_dialogClicksInFlight;
	for (int i = 0; i < inFlight.size(); ++i)
		finishDialogClick(inFlight[i], dialogClickResult(inFlight[i], false, true));
}

// ─── Dialog auto-dismiss rules (dhu.2) ───────────────────────────────────────

HttpResult DzScriptServerPane::handleDialogRuleAdd(const QByteArray& jsonBody)
{
	QVariantMap body;
	std::string parseErrDetail;
	if (!JsonStd::parseObject(jsonBody, body, parseErrDetail))
		return HttpResult(400, stdToQBA(ErrorResponse::build(ErrorCode::INVALID_JSON, parseErrDetail)));

	// Only title and button are read: nothing in the body (an "enabled" key
	// included) can change the auto-dismiss switch.
	for (const char* field : { "title", "button" }) {
		const QVariant v = body.value(field);
		if (!v.isValid() || v.isNull())
			return HttpResult(400, stdToQBA(ErrorResponse::build(ErrorCode::MISSING_FIELD, field)));
		if (v.type() != QVariant::String || v.toString().trimmed().isEmpty())
			return HttpResult(400, stdToQBA(ErrorResponse::build(ErrorCode::INVALID_FIELD,
				std::string(field) + " must be a non-empty string (copy it from GET /dialog)")));
	}

	QString why;
	DialogRule rule;
	const DialogRules::AddResult result =
		m_dialogRules.add(body.value("title").toString(), body.value("button").toString(), &why, &rule);
	if (result == DialogRules::Protected)
		return HttpResult(409, stdToQBA(ErrorResponse::build(ErrorCode::DIALOG_RULE_PROTECTED,
			JsonStd::qstrToStd(why))));
	if (result == DialogRules::LimitReached)
		return HttpResult(409, stdToQBA(ErrorResponse::build(ErrorCode::DIALOG_RULE_LIMIT,
			JsonStd::qstrToStd(why))));
	if (result == DialogRules::Invalid)
		return HttpResult(400, stdToQBA(ErrorResponse::build(ErrorCode::INVALID_FIELD,
			JsonStd::qstrToStd(why))));

	appendLog(QString("[DIALOG] rule %1: \"%2\" -> \"%3\"")
		.arg(result == DialogRules::Replaced ? "replaced" : "added").arg(rule.title).arg(rule.button));
	refreshDialogRulesList();

	JsonBuilder jb;
	jb.startObject();
	jb.addMember("success", true);
	jb.addKey("rule");
	jb.startObject();
	jb.addMember("title",    rule.title);
	jb.addMember("button",   rule.button);
	jb.addMember("added_at", rule.addedAt);
	jb.finishObject();
	jb.addMember("replaced", result == DialogRules::Replaced);
	jb.addMember("enabled",  m_dialogRules.enabled());
	jb.finishObject();
	return HttpResult(200, jb.toString().toUtf8());
}

HttpResult DzScriptServerPane::handleDialogRuleRemove(bool hasTitle, const QByteArray& titleUtf8)
{
	const QString title = QString::fromUtf8(titleUtf8.constData(), titleUtf8.size()).trimmed();
	if (!hasTitle || title.isEmpty())
		return HttpResult(400, stdToQBA(ErrorResponse::build(ErrorCode::MISSING_FIELD, "title")));

	const bool removed = m_dialogRules.remove(title);
	if (removed) {
		appendLog(QString("[DIALOG] rule removed: \"%1\"").arg(title));
		refreshDialogRulesList();
	}

	JsonBuilder jb;
	jb.startObject();
	jb.addMember("success", true);
	jb.addMember("removed", removed);
	jb.finishObject();
	return HttpResult(200, jb.toString().toUtf8());
}

std::string DzScriptServerPane::getHealthJson() const
{
	// Build with std::string only — called from httplib worker threads where Qt string ops are unsafe.
	const long long stallMs = mainThreadStallMs();
	const ModalSnapshot modalSnap = modalSnapshot();
	const char* mainThreadState = "ready";
	if (modalSnap.active) {
		mainThreadState = "modal_blocked";
	} else if (isMainThreadBusy()
	           || (m_bRunning && stallMs > ServerConfig::MAIN_THREAD_STALL_THRESHOLD_MS)) {
		mainThreadState = "busy";
	}

	std::string s = "{\"status\":\"ok\",\"version\":\"";
	s += DZSRV_VERSION_STR;
	s += "\",\"running\":";
	s += m_bRunning ? "true" : "false";
	s += ",\"auth_enabled\":";
	s += m_auth.isEnabled() ? "true" : "false";
	s += ",\"active_requests\":";
	s += std::to_string((int)m_nActiveRequests);
	s += ",\"uptime_seconds\":";
	s += std::to_string((long long)m_metrics.getUptimeSeconds());
	s += ",\"server_instance_id\":\"";
	s.append(m_serverInstanceId.constData(), m_serverInstanceId.size());
	s += "\",\"scene_revision\":";
	s += std::to_string(sceneRevision());
	// Worker-safe (atomic): how long the current server script has run, so a
	// client that timed out can tell Studio is still busy with it.
	const long long scriptMs = MainThreadCall::runningScriptMs();
	s += ",\"script_running_ms\":";
	s += scriptMs >= 0 ? std::to_string(scriptMs) : std::string("null");
	s += ",\"main_thread_state\":\"";
	s += mainThreadState;
	s += "\",\"main_thread_stall_ms\":";
	s += std::to_string(stallMs);
	s += ",\"modal\":";
	if (modalSnap.active) {
		const long long dur = modalSnap.openedAtMs > 0
			? (steadyNowMs() - modalSnap.openedAtMs) : 0;
		s += "{\"active\":true,\"class_name\":\"";
		s += JsonStd::escape(modalSnap.className);
		s += "\",\"duration_ms\":";
		s += std::to_string(dur > 0 ? dur : 0);
		s += "}";
	} else {
		s += "null";
	}
	s += "}";
	return s;
}

std::string DzScriptServerPane::getMetricsJson() const
{
	return m_metrics.toJson((int)m_nActiveRequests, m_dialogRules.autoDismissedCount());
}

// ─── Capabilities (GET /capabilities) ─────────────────────────────────────────

QByteArray DzScriptServerPane::buildCapabilitiesJson(const QString& engineSource) const
{
	// Main thread only: reads GUI-owned settings (see Capabilities.h).
	Capabilities::Inputs in;
	in.serverInstanceId      = m_serverInstanceId;
	m_pluginRegistry.snapshot(&in.pluginRoutes, &in.companions);
	in.maxBodySizeMB         = m_nMaxBodySizeMB;
	in.maxScriptLengthKB     = m_nMaxScriptLengthKB;
	in.maxConcurrentRequests = m_nMaxConcurrentRequests;
	in.asyncMaxQueueDepth    = m_pAsyncMgr ? m_pAsyncMgr->maxQueueDepth()
	                                       : AsyncRequestManager::DEFAULT_MAX_QUEUE_DEPTH;
	in.idempotencyTtlSeconds = m_idempotency.ttlSeconds();
	in.staleJobTimeoutMin    = m_nStaleJobTimeoutMin;
	in.thumbnailExtensions   = m_thumbnailExtensions;
	in.rateLimitEnabled      = m_rateLimiter.isEnabled();
	in.rateLimitMax          = m_pRateLimitMaxSpin ? m_pRateLimitMaxSpin->value()
	                                               : ServerConfig::DEFAULT_RATE_LIMIT_MAX;
	in.rateLimitWindowSeconds = m_pRateLimitWindowSpin ? m_pRateLimitWindowSpin->value()
	                                                   : ServerConfig::DEFAULT_RATE_LIMIT_WINDOW;
	in.authEnabled           = m_auth.isEnabled();
	in.ipWhitelistEnabled    = m_ipWhitelist.isEnabled();
	in.artifactRootsEnabled  = m_artifactRoots.isEnabled();
	in.artifactRoots         = m_artifactRoots.effectiveRoots();
	return Capabilities::build(in, engineSource);
}

void DzScriptServerPane::refreshCapabilitiesSnapshot()
{
	const QByteArray body = buildCapabilitiesJson(QString("snapshot"));
	QMutexLocker lock(&m_capabilitiesMutex);
	m_capabilitiesSnapshot = body;
}

QByteArray DzScriptServerPane::capabilitiesSnapshot() const
{
	QMutexLocker lock(&m_capabilitiesMutex);
	return m_capabilitiesSnapshot;
}

HttpResult DzScriptServerPane::handleCapabilitiesRequest()
{
	refreshCapabilitiesSnapshot();
	return HttpResult(200, buildCapabilitiesJson(QString("live")));
}

bool DzScriptServerPane::isMainThreadBusy() const
{
	if (m_pEventBroker && m_pEventBroker->isBusy()) return true;
	// DzScene's load/save/clear/render signals don't cover every busy window --
	// observed live: DAZ Studio keeps streaming in referenced/lazy-loaded nodes
	// on the main thread for several seconds after sceneLoaded() fires, with no
	// DzScene signal marking that tail. DzProgress/DzBackgroundProgress back the
	// progress indicator DAZ Studio itself shows for exactly that kind of work,
	// so poll it as a second, independent busy signal.
	// Sampled on the main thread by pollProgressBusy(): DzProgress is not
	// safe to call from an HTTP worker.
	if (m_progressBusy.load() != ProgressIdle) return true;
	// A script that has run past the grace period is likely long or stuck on
	// a dialog; anything queued now would wait the whole queue timeout behind
	// it and then fail anyway (daz-script-server-hklf).
	return MainThreadCall::runningScriptMs() >= ServerConfig::BUSY_SCRIPT_GRACE_MS;
}

void DzScriptServerPane::pollProgressBusy()
{
	const long long nowMs = steadyNowMs();
	m_lastGuiTickMs.store(nowMs);

	const int progress = DzBackgroundProgress::isActive() ? ProgressBackground
	                   : DzProgress::isActive()         ? ProgressForeground
	                                                    : ProgressIdle;
	m_progressBusy.store(progress);
	sampleModal(nowMs, progress != ProgressIdle);
	sampleIrayProgress();
}

// ─── Live Iray render progress (main thread) ─────────────────────────────────
//
// Studio's Iray progress dialog and its log are global, not per request, so
// progress is attributed to a request only while EXACTLY ONE server-submitted
// single-frame render is running (RenderProgressBroker::soleRunningSingleFrame).
// Animation renders keep their frame-boundary progress; renders started from
// Studio's own UI have no request id and are unsupported: they get nothing.

#ifdef Q_OS_WIN
// QString -> std::wstring without QString::toStdWString, which the Daz Qt
// build does not export (its wchar_t differs). On Windows wchar_t is UTF-16.
static std::wstring wideFromQString(const QString& s)
{
	const ushort* u = s.utf16();
	return std::wstring(reinterpret_cast<const wchar_t*>(u), static_cast<size_t>(s.length()));
}
#endif

// Daz's log for the Studio this plugin was built for. SDK 4 plugins load only
// into Studio 4 (Studio4\log.txt) and SDK 6 plugins only into Studio 6
// (Studio6\log.txt), so the compile-time SDK major picks the folder without
// hard-coding a runtime version. Empty (no log fields) if APPDATA is unset or
// the file does not exist.
QString DzScriptServerPane::irayLogPath() const
{
#if DAZ_SDK_MAJOR_VERSION >= 6
	const char* studioDir = "Studio6";
#else
	const char* studioDir = "Studio4";
#endif
#if defined(Q_OS_WIN) && QT_VERSION < QT_VERSION_CHECK(5, 10, 0)
	// Qt 4/early Qt 5 (SDK 4) has no qEnvironmentVariable; read the wide
	// environment so a non-ASCII profile name survives (MSVC-only _wgetenv).
	const wchar_t* wide = _wgetenv(L"APPDATA");
	const QString appData = wide ? QString::fromUtf16(reinterpret_cast<const ushort*>(wide)) : QString();
#elif QT_VERSION >= QT_VERSION_CHECK(5, 10, 0)
	const QString appData = qEnvironmentVariable("APPDATA");
#else
	const QString appData = QString::fromLocal8Bit(qgetenv("APPDATA").constData());
#endif
	if (appData.isEmpty()) return QString();
	const QString path = QDir::fromNativeSeparators(appData)
		+ "/DAZ 3D/" + studioDir + "/log.txt";
	return QFileInfo(path).isFile() ? path : QString();
}

void DzScriptServerPane::beginIrayProgress(const QString& requestId)
{
	try {
		m_irayTails.erase(requestId);
		const QString path = irayLogPath();
		if (!path.isEmpty())
#ifdef Q_OS_WIN
			m_irayTails[requestId] = std::make_shared<IrayProgress::LogTail>(
				wideFromQString(path));
#else
			m_irayTails[requestId] = std::make_shared<IrayProgress::LogTail>(
				std::string(path.toUtf8().constData()));
#endif
		m_irayTargetFor.clear();
		m_irayTarget = -1;
		m_lastIraySampleMs = 0;
	} catch (...) {
	}
}

void DzScriptServerPane::endIrayProgress(const QString& requestId)
{
	m_irayTails.erase(requestId);
	if (m_irayTargetFor == requestId) m_irayTargetFor.clear();
}

static std::string widgetText(QWidget* dialog, const char* name)
{
	QWidget* w = dialog->findChild<QWidget*>(QString::fromLatin1(name));
	if (!w) return std::string();
	const QByteArray utf8 = w->property("text").toString().toUtf8();
	return std::string(utf8.constData(), static_cast<size_t>(utf8.size()));
}

// Never throws or blocks; any failure just skips this tick.
void DzScriptServerPane::sampleIrayProgress()
{
	try {
		if (!m_pRenderProgress) return;
		const long long nowMs = steadyNowMs();
		if (m_lastIraySampleMs != 0 && nowMs - m_lastIraySampleMs < 1000) return;

		QString id;
		if (!m_pRenderProgress->soleRunningSingleFrame(&id)) return;
		if (id != m_sCurrentRenderId) return; // the request actually on the main thread
		m_lastIraySampleMs = nowMs; // bounds both the widget scan and log read to 1/s
		std::map<QString, std::shared_ptr<IrayProgress::LogTail> >::iterator tailIt = m_irayTails.find(id);

		// Find the visible Iray progress dialog; keep no widget pointers.
		IrayProgress::Reading r;
		bool found = false;
		const QList<QWidget*> tops = QApplication::topLevelWidgets();
		for (int i = 0; i < tops.size() && !found; ++i) {
			QWidget* w = tops[i];
			if (!w || !w->isVisible()) continue;
			const QMetaObject* mo = w->metaObject();
			if (!mo || !mo->className() || !QByteArray(mo->className()).contains("ProgressDlg")) continue;
			const std::string label = widgetText(w, "ProgressLbl_1");
			const std::string elapsed = widgetText(w, "ProgressElapsedLbl");
			if (label.empty() && elapsed.empty()) continue; // another "Progress" dialog
			int iteration = -1;
			if (!IrayProgress::parseLabel(label, r.phase, iteration)) continue;
			r.iteration = iteration;
			r.elapsedS = IrayProgress::parseElapsedSeconds(elapsed);
			found = true;
		}
		if (!found) return;

		if (tailIt != m_irayTails.end()) {
			r.convergedPercent = tailIt->second->latestConverged();
			if (r.convergedPercent >= 0) {
				if (m_irayTargetFor != id) {
					m_irayTargetFor = id;
					m_irayTarget = convergenceTarget();
					if (m_irayTarget < 0)
						appendLog(QString("[RENDER] %1: Iray convergence target unreadable; "
						                  "progress percent stays 0 (converged_percent still reported)").arg(id));
				}
				// -1 when the target is unreadable: toEventJson then leaves percent at 0.
				r.percent = IrayProgress::percentOf(r.convergedPercent, m_irayTarget);
			}
		}
		const std::string json = IrayProgress::toEventJson(std::string(id.toUtf8().constData()), r);
		m_pRenderProgress->notifyIrayProgress(id, QString::fromUtf8(json.c_str()));
	} catch (...) {
	}
}

// Auto-dismiss by rule (dhu.2). Called on the main thread when sampleModal()
// first sees `modal` (already past the progress-dialog exclusion). Clicks only
// when a person has ticked the pane switch, the title equals a rule's title
// exactly, the rule isn't protected, and exactly one visible enabled button
// has the rule's label. Anything else leaves the dialog reported as blocking.
void DzScriptServerPane::tryAutoDismiss(QWidget* modal, const ModalSnapshot& snap)
{
	if (!m_dialogRules.enabled()) return;
	const QString title = modal->windowTitle().trimmed();
	QString wanted;
	if (!m_dialogRules.lookup(title, &wanted)) return;

	if (m_dialogRules.isPaused(title)) {
		appendLog(QString("[DIALOG] rule for \"%1\" not applied: paused after %2 clicks in %3 s; "
		                  "re-add the rule to resume")
			.arg(title).arg(DialogRules::PAUSE_CLICKS).arg(DialogRules::PAUSE_WINDOW_MS / 1000));
		return;
	}
	QStringList offered;
	for (const std::string& b : snap.buttons) offered << QString::fromUtf8(b.c_str());
	QString reason = DialogRules::protectedReason(title, wanted);
	if (reason.isEmpty())
		reason = DialogRules::protectedDialogReason(QString::fromUtf8(snap.message.c_str()), offered);
	if (!reason.isEmpty()) {
		appendLog(QString("[DIALOG] rule for \"%1\" not applied: protected (%2)").arg(title).arg(reason));
		return;
	}
	std::string why;
	if (!findDialogButton(modal, wanted, &why)) {
		appendLog(QString("[DIALOG] rule for \"%1\" not applied: %2")
			.arg(title).arg(QString::fromUtf8(why.c_str())));
		return;
	}

	// Click from a fresh event-loop pass, not inside the sampler: the click
	// runs the dialog owner's code and may delete the dialog. Re-verify then,
	// since the dialog or its buttons may have changed in between.
	// (Queued slot, not a QTimer functor: Qt4 has no functor singleShot.)
	m_pendingDismiss.dialog = modal;
	m_pendingDismiss.title = title;
	m_pendingDismiss.button = wanted;
	m_pendingDismiss.message = QString::fromUtf8(snap.message.c_str());
	m_pendingDismiss.className = QString::fromUtf8(snap.className.c_str());
	QMetaObject::invokeMethod(this, "runPendingAutoDismiss", Qt::QueuedConnection);
}

void DzScriptServerPane::runPendingAutoDismiss()
{
	const PendingDismiss p = m_pendingDismiss;
	m_pendingDismiss = PendingDismiss();
	if (!m_bRunning || !p.dialog || respondableModal() != p.dialog.data()
	    || p.dialog->windowTitle().trimmed() != p.title || !m_dialogRules.enabled())
		return;
	// The rule may have been removed, replaced or paused (an HTTP DELETE or
	// POST, or the pane) between tryAutoDismiss() and this pass.
	QString current;
	if (!m_dialogRules.lookup(p.title, &current) || current != p.button
	    || m_dialogRules.isPaused(p.title))
		return;
	QAbstractButton* button = findDialogButton(p.dialog.data(), p.button, nullptr);
	if (!button) return;

	// Audit before clicking, as /dialog/respond does: the click may delete
	// the dialog and runs its owner's code.
	const QString audit = QString("[DIALOG] auto-clicked \"%1\" on \"%2\" (%3) by rule")
		.arg(p.button).arg(p.title).arg(p.className);
	appendLog(audit);
	dzApp->log(QString("DazScriptServer: ") + audit);
	DialogAuditEntry entry;
	entry.title = p.title;
	entry.button = p.button;
	entry.className = p.className;
	entry.message = p.message;
	entry.at = DialogRules::nowIsoUtc();
	m_dialogRules.recordAutoClick(entry);
	if (m_dialogRules.noteClickAndMaybePause(p.title, steadyNowMs())) {
		const QString paused = QString("[DIALOG] rule for \"%1\" paused: clicked %2 times in %3 s "
		                               "(the dialog keeps reopening); re-add the rule to resume")
			.arg(p.title).arg(DialogRules::PAUSE_CLICKS).arg(DialogRules::PAUSE_WINDOW_MS / 1000);
		appendLog(paused);
		dzApp->log(QString("DazScriptServer: ") + paused);
	}

	button->click();
	sampleModal(steadyNowMs(), DzBackgroundProgress::isActive() || DzProgress::isActive());
}

void DzScriptServerPane::sampleModal(long long nowMs, bool progressActive)
{
	QWidget* modal = QApplication::activeModalWidget();
	if (modal && progressActive && isProgressDialogWidget(modal)) {
		modal = nullptr;
	}

	// Modals already offered to auto-dismiss: a dialog stays here while it is
	// visible, so when a nested modal it opened closes and it becomes active
	// again, it isn't treated as new and clicked again (dhu.2 review). A
	// dialog that is hidden and shown again counts as a new occurrence.
	for (int i = m_consideredModals.size() - 1; i >= 0; --i) {
		if (!m_consideredModals[i] || !m_consideredModals[i]->isVisible())
			m_consideredModals.removeAt(i);
	}

	if (modal) {
		if (m_pActiveModal.data() != modal) {
			m_pActiveModal = modal;
			const ModalSnapshot snap = extractModalSnapshot(modal, nowMs);
			{
				QMutexLocker lock(&m_modalMutex);
				m_modalSnapshot = snap;
			}
			m_modalBlocked.store(true);
			// Once per modal: a button that doesn't close its dialog is not
			// clicked again on the next tick, nor after a nested modal closes (dhu.2).
			bool considered = false;
			for (const QPointer<QWidget>& seen : m_consideredModals)
				considered = considered || seen.data() == modal;
			if (!considered) {
				m_consideredModals << QPointer<QWidget>(modal);
				tryAutoDismiss(modal, snap);
			}
		}
	} else if (m_pActiveModal || m_modalBlocked.load()) {
		m_pActiveModal = nullptr;
		{
			QMutexLocker lock(&m_modalMutex);
			m_modalSnapshot = ModalSnapshot();
		}
		m_modalBlocked.store(false);
	}
}

std::string DzScriptServerPane::mainThreadBusyMessage() const
{
	if (m_pEventBroker && m_pEventBroker->busyReason() != MainThreadBusy::Idle) {
		return MainThreadBusy::reasonMessage(m_pEventBroker->busyReason());
	}
	// isMainThreadBusy()'s second check (DzProgress/DzBackgroundProgress) has
	// no matching SceneEventBroker reason -- distinguish the two paths so a
	// caller isn't left with a generic message for what's usually several
	// seconds of DAZ Studio streaming in lazy-loaded content after a scene
	// load, not a real hang. Neither DzProgress nor DzBackgroundProgress
	// exposes a readable status/info string (setInfo() has no getter), so
	// this is the most specific message obtainable from the SDK.
	const long long scriptMs = MainThreadCall::runningScriptMs();
	if (scriptMs >= ServerConfig::BUSY_SCRIPT_GRACE_MS) {
		return "a script has been running on DAZ Studio's main thread for "
			+ std::to_string(scriptMs / 1000)
			+ " s (it may be long-running, or waiting on a dialog in DAZ Studio); "
			  "wait for it to finish before sending more requests";
	}
	const int progress = m_progressBusy.load();
	if (progress == ProgressBackground) {
		return "DAZ Studio is busy loading background content (e.g. lazy-loaded/referenced scene assets)";
	}
	if (progress == ProgressForeground) {
		return "DAZ Studio is showing a progress dialog for a foreground operation";
	}
	return "DAZ Studio is busy";
}

// ─── Scene I/O ────────────────────────────────────────────────────────────────

// RAII guard for MainThreadBusy state, for handlers that perform a long
// synchronous operation without going through the DzScene signal that would
// normally bracket it (e.g. save-copy's QFile::copy fast path, which never
// calls DzScene::saveScene() and so never fires sceneSaveStarting/sceneSaved).
// enterBusy()/exitBusy() are depth-counted, so nesting with signal-driven
// busy tracking (e.g. a saveScene() call also covered by this same guard) is safe.
struct BusyScope {
	SceneEventBroker* broker;

	BusyScope(SceneEventBroker* b, MainThreadBusy::Reason reason) : broker(b) {
		if (broker) broker->enterBusy(reason);
	}
	~BusyScope() { if (broker) broker->exitBusy(); }

private:
	BusyScope(const BusyScope&);
	BusyScope& operator=(const BusyScope&);
};

// Copies of a scene file and its thumbnails, taken before saveScene() writes
// over them, so save-copy can put the files back as they were.
struct SceneFileBackup {
	QList<QPair<QString, QString> > files;   // original path, temp copy
	bool keepCopies;

	SceneFileBackup() : keepCopies(false) {}
	~SceneFileBackup() {
		if (keepCopies) return;
		for (int i = 0; i < files.size(); ++i)
			QFile::remove(files[i].second);
	}

	bool take(const QString& scenePath) {
		const QFileInfo info(scenePath);
		QStringList paths;
		paths << scenePath
		      << scenePath + ".png"
		      << info.dir().filePath(info.completeBaseName() + ".tip.png");
		const QString stem = QDir(QDir::tempPath()).filePath(
			"dss-savecopy-" + QtCompat::uuidWithoutBraces());
		for (int i = 0; i < paths.size(); ++i) {
			if (!QFile::exists(paths[i])) continue;
			const QString copy = stem + "-" + QString::number(i);
			if (!QFile::copy(paths[i], copy)) return false;
			files << qMakePair(paths[i], copy);
		}
		return true;
	}

	// On failure the temp copies are left on disk; firstCopy() names the scene's.
	// TODO: QFile::remove() + QFile::copy() from QDir::tempPath() is not atomic
	// (if copy fails or is interrupted, the target is left missing/partial,
	// though the temp copy is preserved). If this becomes an issue in practice,
	// stage each backup to a sibling temp file in the target's own directory
	// first (so disk-full/I/O errors fail before touching the original), then
	// replace via QFile::remove() + QFile::rename() (see SettingsService.cpp) or
	// OS-native atomic replace (MoveFileExW on Windows, rename() on POSIX).
	bool restore() {
		bool ok = true;
		for (int i = 0; i < files.size(); ++i) {
			QFile::remove(files[i].first);
			if (!QFile::copy(files[i].second, files[i].first)) ok = false;
		}
		keepCopies = !ok;
		return ok;
	}

	QString firstCopy() const { return files.isEmpty() ? QString() : files[0].second; }

private:
	SceneFileBackup(const SceneFileBackup&);
	SceneFileBackup& operator=(const SceneFileBackup&);
};

HttpResult DzScriptServerPane::handleSaveCopy(const QByteArray& jsonBody)
{
	// ── Parse ─────────────────────────────────────────────────────────────────
	QVariantMap body;
	std::string parseErrDetail;
	if (!JsonStd::parseObject(jsonBody, body, parseErrDetail)) {
		return HttpResult(400, stdToQBA(
			ErrorResponse::build(ErrorCode::INVALID_JSON, parseErrDetail)));
	}

	QString destPath = body.value("path").toString().trimmed();

	if (destPath.isEmpty()) {
		return HttpResult(400, stdToQBA(
			ErrorResponse::build(ErrorCode::MISSING_FIELD, "path")));
	}

	if (!dzScene) {
		return HttpResult(500, stdToQBA(
			ErrorResponse::build(ErrorCode::INTERNAL_ERROR, "dzScene is null")));
	}

	// ── Snapshot current state ────────────────────────────────────────────────
	QString origFilename = dzScene->getFilename();
	bool    wasDirty     = dzScene->needsSave();

	// Neither branch below is guaranteed to be bracketed by DzScene's own
	// sceneSaveStarting/sceneSaved signals (Case 1's QFile::copy never calls
	// DzScene::saveScene() at all), so track busy state explicitly here rather
	// than relying solely on signal-driven detection. See daz-script-server-aaa.
	BusyScope busyGuard(m_pEventBroker, MainThreadBusy::SceneSaving);

	// ── Case 1: clean scene with a saved file — skip serialisation entirely ──
	// QFile::copy does not touch DAZ Studio scene state at all.
	if (!wasDirty && !origFilename.isEmpty() && QFile::exists(origFilename)) {
		if (QFile::exists(destPath))
			QFile::remove(destPath);
		if (!QFile::copy(origFilename, destPath)) {
			return HttpResult(500, stdToQBA(
				ErrorResponse::build(ErrorCode::INTERNAL_ERROR, "file copy failed")));
		}
		JsonBuilder jb;
		jb.startObject();
		jb.addMember("ok",     true);
		jb.addMember("path",   destPath);
		jb.addMember("source", origFilename);
		jb.addMember("method", "copy");
		jb.finishObject();
		return HttpResult(200, jb.toString().toUtf8());
	}

	// ── Case 2: scene needs serialisation ────────────────────────────────────
	// saveScene() serialises the current in-memory state to destPath.
	// If it also updates the scene's internal filename pointer we restore it
	// immediately with a second saveScene() call.  A double-write is the only
	// available option when the scene has unsaved changes: doSave(saveOnly=true)
	// is compiled out in all current DAZ Studio 4.x DSON_IO builds.
	//
	// That second call would save the unsaved changes over the scene's own
	// file, so the file is copied aside first and put back afterwards. Taken
	// before the first save so a failure here leaves the scene untouched.
	SceneFileBackup origBackup;
	const bool keepOriginal = !origFilename.isEmpty() && QFile::exists(origFilename)
		&& QFileInfo(origFilename) != QFileInfo(destPath);
	if (keepOriginal && !origBackup.take(origFilename)) {
		return HttpResult(500, stdToQBA(
			ErrorResponse::build(ErrorCode::INTERNAL_ERROR,
				"could not back up the scene's own file before saving; nothing was written")));
	}

	DzError err = dzScene->saveScene(destPath);
	if (err != DZ_NO_ERROR) {
		return HttpResult(500, stdToQBA(
			ErrorResponse::build(ErrorCode::INTERNAL_ERROR,
				"saveScene failed (code " + std::to_string((int)err) + ")")));
	}

	std::string method = "serialize";
	bool originalRestored = false;

	// Restore internal filename if saveScene changed it
	if (dzScene->getFilename() != origFilename) {
		method = "serialize+restore";
		if (!origFilename.isEmpty()) {
			// This writes the unsaved changes to the original file; the
			// backup taken above undoes that below.
			dzScene->saveScene(origFilename);
			if (keepOriginal) {
				if (!origBackup.restore()) {
					if (wasDirty)
						dzScene->markChanged();
					return HttpResult(500, stdToQBA(
						ErrorResponse::build(ErrorCode::INTERNAL_ERROR,
							"the copy was written, but the scene's own file now holds the unsaved "
							"changes and could not be put back; its previous contents are in "
							+ origBackup.firstCopy().toStdString())));
				}
				originalRestored = true;
			}
		}
	}

	// Restore dirty flag
	if (wasDirty)
		dzScene->markChanged();

	JsonBuilder jb;
	jb.startObject();
	jb.addMember("ok",     true);
	jb.addMember("path",   destPath);
	jb.addMember("source", origFilename);
	jb.addMember("method", QString::fromStdString(method));
	if (originalRestored)
		jb.addMember("original_preserved", true);
	jb.finishObject();
	return HttpResult(200, jb.toString().toUtf8());
}

#include "moc_DzScriptServerPane.cpp"
