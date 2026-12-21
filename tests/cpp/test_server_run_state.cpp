// Behavior tests for ServerRunState (daz-script-server-qp71): the lifetime gate
// that keeps the pane alive for every HTTP worker. Std only.
#include "ServerRunState.h"

#include <atomic>
#include <chrono>
#include <cstdio>
#include <memory>
#include <thread>

static int g_failures = 0;

#define CHECK(cond)                                                              \
	do {                                                                         \
		if (!(cond)) {                                                           \
			std::fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
			++g_failures;                                                        \
		}                                                                        \
	} while (0)

using Clock = std::chrono::steady_clock;

static void sleepMs(int ms) { std::this_thread::sleep_for(std::chrono::milliseconds(ms)); }

static void testEnterAndRelease() {
	auto run = std::make_shared<ServerRunState>();
	CHECK(run->isIdle());
	{
		ServerRunState::Token a = run->enter();
		CHECK(a);
		CHECK(run->active() == 1);
		ServerRunState::Token copy = a;   // an SSE releaser keeps a copy
		a.reset();
		CHECK(run->active() == 1);        // still held by the copy
	}
	CHECK(run->isIdle());
}

static void testCloseRefusesNewWorkersButNotRunningOnes() {
	auto run = std::make_shared<ServerRunState>();
	ServerRunState::Token inFlight = run->enter();
	CHECK(!run->stopping());
	run->close();
	CHECK(run->stopping());
	CHECK(!run->enter());                 // a late request is refused
	CHECK(run->active() == 1);            // the running one is still counted
	CHECK(!run->waitIdle(20));            // and the owner must wait for it
	inFlight.reset();
	CHECK(run->waitIdle(20));
	run->close();                         // idempotent
}

static void testScopeExposesCurrentRun() {
	auto run = std::make_shared<ServerRunState>();
	CHECK(ServerRunState::current() == nullptr);
	{
		ServerRunState::Token t = run->enter();
		ServerRunState::Scope scope(run.get(), t);
		CHECK(ServerRunState::current() == run.get());
		ServerRunState::Token held = ServerRunState::currentToken();
		CHECK(held);
		CHECK(run->active() == 1);        // same hold, not a second one
	}
	CHECK(ServerRunState::current() == nullptr);
	CHECK(run->isIdle());
}

// A pending long poll sees stopping() and returns, so a stop does not sit out
// its full wait.
static void testLongPollEndsOnStop() {
	auto run = std::make_shared<ServerRunState>();
	std::atomic<bool> returned(false);
	std::thread poll([&] {
		ServerRunState::Token t = run->enter();
		if (!t) return;
		while (!run->stopping())
			sleepMs(5);
		returned = true;
	});
	sleepMs(30);
	const auto start = Clock::now();
	run->close();
	CHECK(run->waitIdle(2000));
	CHECK(returned);
	CHECK(Clock::now() - start < std::chrono::milliseconds(1000));
	poll.join();
}

// Disposal: the owner frees the "pane" only once the run is idle, however many
// workers are mid-flight, and no worker touches it afterwards. Late workers are
// refused at the gate. Run under a sanitizer to make a violation loud.
static void testDisposalWaitsForWorkers() {
	for (int round = 0; round < 50; ++round) {
		struct Pane { std::atomic<int> alive{1}; };
		auto run = std::make_shared<ServerRunState>();
		Pane* pane = new Pane();
		std::atomic<int> touchedAfterFree(0);
		std::atomic<bool> freed(false);

		std::thread workers[8];
		for (auto& w : workers) {
			w = std::thread([&] {
				for (int i = 0; i < 20; ++i) {
					ServerRunState::Token t = run->enter();
					if (!t) return;
					if (freed) ++touchedAfterFree;
					pane->alive.fetch_add(1);   // use the pane
					sleepMs(1);
					pane->alive.fetch_sub(1);
				}
			});
		}
		sleepMs(3);
		run->close();
		CHECK(run->waitIdle(5000));
		freed = true;
		delete pane;                      // defined final release
		for (auto& w : workers) w.join();
		CHECK(touchedAfterFree == 0);
	}
}

// Restart: a new run is independent of the old one still draining.
static void testRunsAreIndependent() {
	auto oldRun = std::make_shared<ServerRunState>();
	ServerRunState::Token oldWorker = oldRun->enter();
	oldRun->close();
	auto newRun = std::make_shared<ServerRunState>();
	CHECK(!newRun->stopping());
	ServerRunState::Token t = newRun->enter();
	CHECK(t);
	CHECK(oldRun->active() == 1);
	CHECK(newRun->active() == 1);
}

// The token keeps the state alive: a worker may outlive the owner's reference.
static void testTokenOutlivesOwner() {
	ServerRunState::Token t;
	{
		auto run = std::make_shared<ServerRunState>();
		t = run->enter();
	}
	t.reset();   // must not crash
}

int main() {
	testEnterAndRelease();
	testCloseRefusesNewWorkersButNotRunningOnes();
	testScopeExposesCurrentRun();
	testLongPollEndsOnStop();
	testDisposalWaitsForWorkers();
	testRunsAreIndependent();
	testTokenOutlivesOwner();
	if (g_failures) {
		std::fprintf(stderr, "%d failure(s)\n", g_failures);
		return 1;
	}
	std::puts("ServerRunStateTests: all passed");
	return 0;
}
