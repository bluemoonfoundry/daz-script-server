// Pure-std parsers for Iray render progress: the labels of Daz's Iray
// progress dialog and lines of Daz's log. No Daz SDK or Qt dependency so the
// functions can be unit-tested standalone (tests/cpp/test_iray_progress.cpp).
#pragma once

#include <filesystem>
#include <string>

namespace IrayProgress {

struct Reading {
	std::string phase;
	int iteration = -1;
	int elapsedS = -1;
	double convergedPercent = -1;
	double percent = -1;
};

// "Iray (Iteration) : 110" -> phase "Iteration", iteration 110.
// "Iray (Scene Access) : Retrieving textures" -> phase
// "Scene Access: Retrieving textures"; iteration left unchanged.
// Anything else returns false and leaves the outputs untouched.
bool parseLabel(const std::string& text, std::string& phase, int& iteration);

// "Elapsed Time: 1 minute 24 seconds" -> 84. -1 when unparsable.
int parseElapsedSeconds(const std::string& text);

// "... rend progr: 91.46% of image converged" -> 91.46. -1 for other lines.
double parseConvergedPercent(const std::string& logLine);

// "... rend progr: Convergence threshold reached."
bool isConvergenceReached(const std::string& logLine);

// min(100, converged / target * 100); -1 if either is <= 0.
double percentOf(double convergedPercent, double target);

// Follows the growing Daz log and reports the newest "% of image converged"
// value. Only bytes appended since the previous call are read. A file that is
// missing, unreadable or shrinks below the remembered offset (truncation or
// rotation) marks the tail dead; it then returns the last known value forever.
class LogTail {
public:
	explicit LogTail(const std::string& path);
	// Wide path, so a non-ASCII Windows profile name opens correctly.
	explicit LogTail(const std::wstring& path);

	// Newest convergence percent seen so far; -1 if none.
	double latestConverged();
	bool dead() const { return m_dead; }

private:
	void open();
	std::filesystem::path m_path;
	long long m_offset = 0;
	std::string m_partial; // trailing text with no newline yet
	double m_last = -1;
	bool m_dead = false;
};

// Always request_id and percent (0 when r.percent < 0); other fields only
// when set.
std::string toEventJson(const std::string& requestId, const Reading& r);

} // namespace IrayProgress
