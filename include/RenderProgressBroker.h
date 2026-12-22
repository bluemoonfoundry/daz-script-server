#pragma once
#include <QtCore/qmap.h>
#include <QtCore/qmutex.h>
#include <QtCore/qlist.h>
#include <QtCore/qset.h>
#include <QtCore/qstring.h>
#include <QtCore/qstringlist.h>

class SubscriberQueue; // full definition only needed in RenderProgressBroker.cpp
#include "ErrorResponse.h"

// Per-render SSE progress broker.
//
// Lifecycle per request:
//   setOutputPath()   — called on main thread when render is enqueued
//   watchRequest()    — called from HTTP thread; registers a subscriber queue
//   notifyStarted()   — called on main thread when render begins executing
//   notifyProgress()  — animation renders, once per frame boundary. Studio 4:
//                       main thread, from onMessagePosted's [DAZPY_FRAME]
//                       marker. Studio 6 (print() is shimmed): the SSE
//                       handler thread, polling AsyncRequestManager::
//                       frameProgress() for the job's frame report.
//   notifyCompleted() — called on main thread after successful render
//   notifyFailed()    — main thread after a failed/cancelled render; also any
//                       thread when a render is cancelled before it starts
//
// DAZ SDK reality: DzRenderer exposes no renderProgress(int) signal, and
// live testing confirmed Iray posts no parseable progress text through the
// debug-message channel either (see bd daz-script-server-88wm). So intra-
// frame percent is not obtainable; notifyProgress() only reports frame-level
// progress for multi-frame animation renders (single-frame renders still
// only get the 0% start / terminal finish events).

class RenderProgressBroker {
public:
    RenderProgressBroker();

    // Main thread: store output_path when the render job is enqueued.
    void setOutputPath(const QString& requestId, const QString& outputPath);

    // HTTP thread: register a queue to watch a render request.
    // If a terminal event is already stored, pushes it and closes the queue immediately.
    // Returns false if requestId is unknown (caller should 404).
    bool watchRequest(const QString& requestId, SubscriberQueue* queue);
    void unwatchRequest(const QString& requestId, SubscriberQueue* queue);

    // Main thread: mark a request as an animation render (set when it is
    // enqueued). Animations keep their frame-boundary progress only.
    void markAnimation(const QString& requestId);

    // Main thread: lifecycle notifications from processNextAsyncRequest.
    void notifyStarted(const QString& requestId);

    // True (and *outId set) only while exactly one request has started and
    // not yet ended, and that request is a single-frame render. Used to
    // decide whether Studio's global Iray progress dialog and log can be
    // attributed to a request. Any thread.
    bool soleRunningSingleFrame(QString* outId) const;

    // Live Iray progress: eventJson is the "progress" data payload (see
    // IrayProgress::toEventJson). Pushed to watchers and stored as the latest
    // progress event for late subscribers, unless the request already has a
    // terminal event, is unknown, or the payload equals the last one pushed.
    void notifyIrayProgress(const QString& requestId, const QString& eventJson);

    // Frame-boundary progress for animation renders. frame is 1-based (frame
    // N of totalFrames about to start). Sends percent = 100 * (frame-1) /
    // totalFrames. Called from the main thread (Studio 4 print marker) and
    // from SSE handler threads (Studio 6 frame-report polling), so it only
    // pushes when frame moves past the last one sent: concurrent pollers and
    // both sources never duplicate or reorder events. The latest progress
    // event is replayed to subscribers that join mid-render.
    void notifyProgress(const QString& requestId, int frame, int totalFrames);

    // outputFiles: the job's declared output files (its artifact manifest).
    // file_size_bytes is their summed size; when empty, the size of the path
    // stored by setOutputPath() (-1 if none was stored).
    // queueWaitMs: time from submission to main-thread start; when >= 0 the
    // event also carries queue_wait_ms and exec_ms (= durationMs) (dhu.3).
    void notifyCompleted(const QString& requestId, int durationMs,
                         const QStringList& outputFiles, qint64 queueWaitMs = -1);
    // code: SCRIPT_ERROR for a failed render, JOB_CANCELLED for a cancelled one.
    void notifyFailed(const QString& requestId, ErrorCode code, const QString& error,
                      int durationMs, qint64 queueWaitMs = -1);

    // Main thread: release the watches of expired jobs (called with the ids
    // AsyncRequestManager::cleanupExpired() removed). Terminal replay therefore
    // lasts exactly as long as the job record. Open queues are closed.
    // Returns the number of watches released.
    int forget(const QStringList& requestIds);

    // Number of retained watches (tests/diagnostics).
    int watchCount() const;

    // Close all queues on server stop so SSE handler threads can exit.
    void stopAll();

private:
    // Push a non-terminal event to all watchers (does not close queues).
    void pushEvent(const QString& requestId, const QString& sseEvent);
    // Store the terminal event, push it to all watchers, and close them.
    void publishTerminal(const QString& requestId, const QString& sseEvent);

    static QString makeEvent(const QString& type, const QString& dataJson);

    struct RequestWatch {
        RequestWatch() : lastFrame(0) {}
        QString                 outputPath;
        QString                 terminalEvent; // non-empty once complete/error
        QString                 lastProgressEvent; // latest frame event, for late subscribers
        int                     lastFrame;     // highest frame pushed (0 = none)
        bool                    running = false;   // started, no terminal event yet
        bool                    animation = false; // frame-tracked render
        QList<SubscriberQueue*> queues;
    };
    QMap<QString, RequestWatch> m_watches;
    // Ids that started and have no terminal event; keeps the main-thread
    // sampler (soleRunningSingleFrame) off the historical watches.
    QSet<QString>               m_running;
    mutable QMutex              m_mutex;
};
