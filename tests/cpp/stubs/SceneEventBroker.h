#pragma once
// Test stub: RenderProgressBroker only needs SubscriberQueue::push/close, and the
// real header drags in the Daz SDK. Shadows include/SceneEventBroker.h for
// RenderProgressTests only (stubs/ comes first on its include path).
#include <QtCore/qstring.h>
#include <QtCore/qstringlist.h>

class SubscriberQueue {
public:
    SubscriberQueue() : closed(false) {}
    void push(const QString& e) { events.append(e); }
    void close() { closed = true; }
    QStringList events;
    bool        closed;
};
