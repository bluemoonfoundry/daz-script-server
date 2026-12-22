// Retention tests for RenderProgressBroker (eix6): watches live exactly as long
// as the async job record, and the sampler only sees running jobs.
#include "RenderProgressBroker.h"
#include "SceneEventBroker.h" // stubs/ copy

#include <cstdio>

static int g_failures = 0;
#define CHECK(cond)                                                              \
	do {                                                                         \
		if (!(cond)) {                                                           \
			std::fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
			++g_failures;                                                        \
		}                                                                        \
	} while (0)

static void finish(RenderProgressBroker& b, const QString& id) {
	b.setOutputPath(id, QString());
	b.notifyStarted(id);
	b.notifyCompleted(id, 5, QStringList());
}

static void testTerminalReplayWhileJobExists() {
	RenderProgressBroker b;
	finish(b, "a");
	SubscriberQueue q;
	CHECK(b.watchRequest("a", &q));
	CHECK(q.closed);
	CHECK(!q.events.isEmpty() && q.events.last().startsWith("event: complete"));
}

static void testForgetReleasesWatches() {
	RenderProgressBroker b;
	QStringList ids;
	for (int batch = 0; batch < 5; ++batch) {
		for (int i = 0; i < 20; ++i) {
			QString id = QString("r%1_%2").arg(batch).arg(i);
			finish(b, id);
			ids.append(id);
		}
		CHECK(b.watchCount() == 20);
		CHECK(b.forget(ids) == 20);
		CHECK(b.watchCount() == 0);
		ids.clear();
	}
	SubscriberQueue q;
	CHECK(!b.watchRequest("r0_0", &q)); // expired -> 404
	CHECK(b.forget(QStringList("nope")) == 0);
}

static void testForgetClosesOpenQueuesAndRunning() {
	RenderProgressBroker b;
	b.setOutputPath("x", QString());
	b.notifyStarted("x");
	SubscriberQueue q;
	CHECK(b.watchRequest("x", &q));
	QString id;
	CHECK(b.soleRunningSingleFrame(&id) && id == "x");
	CHECK(b.forget(QStringList("x")) == 1);
	CHECK(q.closed);
	CHECK(!b.soleRunningSingleFrame(&id));
}

static void testSamplerIgnoresHistory() {
	RenderProgressBroker b;
	for (int i = 0; i < 50; ++i) finish(b, QString("old%1").arg(i));
	b.setOutputPath("cur", QString());
	b.notifyStarted("cur");
	QString id;
	CHECK(b.soleRunningSingleFrame(&id) && id == "cur");
	b.setOutputPath("anim", QString());
	b.markAnimation("anim");
	b.notifyStarted("anim");
	CHECK(!b.soleRunningSingleFrame(&id)); // two running
	b.notifyFailed("cur", ErrorCode::SCRIPT_ERROR, "x", 1);
	CHECK(!b.soleRunningSingleFrame(&id)); // sole one is an animation
}

int main() {
	testTerminalReplayWhileJobExists();
	testForgetReleasesWatches();
	testForgetClosesOpenQueuesAndRunning();
	testSamplerIgnoresHistory();
	if (g_failures) { std::fprintf(stderr, "%d failure(s)\n", g_failures); return 1; }
	std::puts("RenderProgressTests: ok");
	return 0;
}
