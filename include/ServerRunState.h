// Per-run lifetime state for the HTTP server (daz-script-server-qp71).
//
// Route lambdas capture the pane, and httplib runs them on raw threads that can
// outlive a stop (a long poll, a blocked main-thread call) or even the pane's
// destructor wait. One ServerRunState is created per Start. Every worker enters
// it before it touches the pane and holds the returned token until it is done,
// so the owner can:
//   * close() it: no new worker gets in, and stopping() turns true so long
//     polls and SSE loops end promptly;
//   * wait for idle: the last worker has let go, so the pane and the services
//     its handlers reach can be freed.
// Std only, so the behaviour is unit-tested without the Daz SDK or Qt.
#pragma once

#include <chrono>
#include <condition_variable>
#include <memory>
#include <mutex>

class ServerRunState : public std::enable_shared_from_this<ServerRunState> {
public:
	// Holds the run open. Copyable: an SSE releaser or chunk provider that
	// outlives its handler keeps a copy until the stream closes.
	using Token = std::shared_ptr<void>;

	// An empty token means the run is closed: answer 503 and touch nothing.
	Token enter()
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (m_closed)
			return Token();
		++m_active;
		std::shared_ptr<ServerRunState> self = shared_from_this();
		return Token(&m_tag, [self](void*) { self->leave(); });
	}

	// No new entries; stopping() reads true from now on. Idempotent.
	void close()
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		m_closed = true;
	}

	bool stopping() const
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		return m_closed;
	}

	int active() const
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		return m_active;
	}

	bool isIdle() const { return active() == 0; }

	// Blocks until no worker holds a token, or the timeout passes. The pane
	// polls isIdle() instead so it can keep delivering events meanwhile.
	bool waitIdle(int timeoutMs)
	{
		std::unique_lock<std::mutex> lock(m_mutex);
		return m_idle.wait_for(lock, std::chrono::milliseconds(timeoutMs),
		                       [this] { return m_active == 0; });
	}

	// The run the calling worker thread is serving, for helpers that cannot be
	// handed it (toContext, SSE setup). Set by Scope on the worker's stack.
	static ServerRunState* current() { return t_current; }
	static Token           currentToken() { return t_token; }

	class Scope {
	public:
		Scope(ServerRunState* run, const Token& token)
			: m_prevRun(t_current), m_prevToken(t_token)
		{
			t_current = run;
			t_token   = token;
		}
		~Scope()
		{
			t_current = m_prevRun;
			t_token   = m_prevToken;
		}
		Scope(const Scope&)            = delete;
		Scope& operator=(const Scope&) = delete;
	private:
		ServerRunState* m_prevRun;
		Token           m_prevToken;
	};

private:
	void leave()
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (--m_active == 0)
			m_idle.notify_all();
	}

	mutable std::mutex      m_mutex;
	std::condition_variable m_idle;
	int                     m_active = 0;
	bool                    m_closed = false;
	char                    m_tag    = 0;

	static thread_local ServerRunState* t_current;
	static thread_local Token           t_token;
};

inline thread_local ServerRunState* ServerRunState::t_current = nullptr;
inline thread_local ServerRunState::Token ServerRunState::t_token;
