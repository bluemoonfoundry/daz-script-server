// Standalone test for IrayProgress (std only; no Daz SDK, no Qt).
#include "IrayProgress.h"

#include <cmath>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <clocale>
#include <string>

using namespace IrayProgress;

static int g_failures = 0;

#define CHECK(cond)                                                          \
	do {                                                                     \
		if (!(cond)) {                                                       \
			std::fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
			++g_failures;                                                    \
		}                                                                    \
	} while (0)

static bool near(double a, double b) { return std::fabs(a - b) < 0.01; }
static bool has(const std::string& s, const std::string& sub) {
	return s.find(sub) != std::string::npos;
}

static void testParseLabel() {
	std::string phase;
	int it = -1;
	CHECK(parseLabel("Iray (Iteration) : 110", phase, it));
	CHECK(phase == "Iteration");
	CHECK(it == 110);

	phase.clear();
	it = -1;
	CHECK(parseLabel("Iray (Scene Access) : Retrieving textures", phase, it));
	CHECK(phase == "Scene Access: Retrieving textures");
	CHECK(it == -1);

	phase.clear();
	CHECK(parseLabel("Iray (Scene Traversal) : Retrieving journal and checking for changes", phase, it));
	CHECK(phase == "Scene Traversal: Retrieving journal and checking for changes");
	CHECK(it == -1);

	phase = "keep";
	it = 7;
	CHECK(!parseLabel("Rendering...", phase, it));
	CHECK(!parseLabel("", phase, it));
	CHECK(phase == "keep" && it == 7);
}

static void testElapsed() {
	CHECK(parseElapsedSeconds("Elapsed Time: 21 seconds") == 21);
	CHECK(parseElapsedSeconds("Elapsed Time: 1 minute 24 seconds") == 84);
	CHECK(parseElapsedSeconds("Elapsed Time: 1 minute 0 seconds") == 60);
	CHECK(parseElapsedSeconds("Elapsed Time: 1 hour 2 minutes 3 seconds") == 3723);
	CHECK(parseElapsedSeconds("Elapsed Time: ...") == -1);
	CHECK(parseElapsedSeconds("") == -1);
}

static void testLog() {
	const std::string pre = "2026-12-20 10:04:02.987 Iray [INFO] - IRAY:RENDER ::   1.0   IRAY   rend ";
	CHECK(near(parseConvergedPercent(pre + "progr: 91.46% of image converged"), 91.46));
	CHECK(parseConvergedPercent(pre + "info : Using iray core convergence estimate.") == -1);
	CHECK(!isConvergenceReached(pre + "progr: 91.46% of image converged"));
	CHECK(isConvergenceReached(
		"2026-12-20 10:04:15.719 Iray [INFO] - IRAY:RENDER ::   1.0   IRAY   rend progr: Convergence threshold reached."));
}

static void testPercentOf() {
	CHECK(near(percentOf(94.11, 95), 99.07));
	CHECK(percentOf(99, 95) == 100);
	CHECK(percentOf(50, -1) == -1);
	CHECK(percentOf(0, 95) == -1);
}

static void testJson() {
	CHECK(toEventJson("r1", Reading{}) == "{\"request_id\":\"r1\",\"percent\":0}");

	Reading r;
	r.phase = "Scene \"Access\"";
	r.iteration = 110;
	r.elapsedS = 84;
	r.convergedPercent = 91.46;
	r.percent = 96.274;
	const std::string j = toEventJson("r2", r);
	CHECK(has(j, "\"request_id\":\"r2\""));
	CHECK(has(j, "\"phase\":\"Scene \\\"Access\\\"\""));
	CHECK(has(j, "\"iteration\":110"));
	CHECK(has(j, "\"elapsed_s\":84"));
	CHECK(has(j, "\"converged_percent\":91.46"));
	CHECK(has(j, "\"percent\":96.27"));
}

static const char* kRend = "2026-12-20 10:04:02.987 Iray [INFO] - IRAY:RENDER ::   1.0   IRAY   rend ";

static std::string convLine(const char* pct) {
	return std::string(kRend) + "progr: " + pct + "% of image converged\n";
}

static void writeFile(const std::string& path, const std::string& text, bool append) {
	std::ofstream f(path, std::ios::binary | (append ? std::ios::app : std::ios::trunc));
	f << text;
}

static void testLogTail() {
	const std::string path =
		(std::filesystem::temp_directory_path() / "iray_progress_logtail_test.log").string();
	std::filesystem::remove(path);

	// Missing file: dead, no value.
	{
		LogTail t(path);
		CHECK(t.dead());
		CHECK(t.latestConverged() == -1);
	}

	// Lines before construction are ignored.
	writeFile(path, convLine("50.00"), false);
	LogTail t(path);
	CHECK(!t.dead());
	CHECK(t.latestConverged() == -1);

	// Two appended convergence lines: the second wins.
	writeFile(path, convLine("60.10") + convLine("70.20"), true);
	CHECK(near(t.latestConverged(), 70.20));

	// Unrelated lines keep the last value.
	writeFile(path, "2026-12-20 10:04:03.000 Daz [INFO] - something else\n", true);
	CHECK(near(t.latestConverged(), 70.20));

	// A line split across two reads still parses.
	const std::string full = convLine("80.30");
	writeFile(path, full.substr(0, 40), true);
	CHECK(near(t.latestConverged(), 70.20));
	writeFile(path, full.substr(40), true);
	CHECK(near(t.latestConverged(), 80.30));
	CHECK(!t.dead());

	// Truncation below the offset: dead, last value kept.
	writeFile(path, "short\n", false);
	CHECK(near(t.latestConverged(), 80.30));
	CHECK(t.dead());
	writeFile(path, convLine("99.00"), true);
	CHECK(near(t.latestConverged(), 80.30));

	std::filesystem::remove(path);
}

static void testWidePath() {
	const std::filesystem::path path =
		std::filesystem::temp_directory_path() / L"iray_progress_\u00e9_test.log";
	std::filesystem::remove(path);
	{ std::ofstream f(path, std::ios::binary); f << convLine("50.00"); }
	LogTail t(path.wstring());
	CHECK(!t.dead());
	{ std::ofstream f(path, std::ios::binary | std::ios::app); f << convLine("61.25"); }
	CHECK(near(t.latestConverged(), 61.25));
	std::filesystem::remove(path);
}

static void testLocaleIndependence() {
	const char* names[] = {"de_DE.UTF-8", "de_DE", "German_Germany.1252", "German", "fr_FR.UTF-8", "fr_FR", "French"};
	bool set = false;
	for (const char* n : names)
		if (std::setlocale(LC_ALL, n)) {
			char buf[16];
			std::snprintf(buf, sizeof buf, "%.1f", 1.5);
			if (buf[1] == ',') { set = true; break; }
		}
	if (!set) {
		std::setlocale(LC_ALL, "C");
		std::fprintf(stderr, "skip: no decimal-comma locale available\n");
		return;
	}
	Reading r;
	r.percent = 96.27;
	r.convergedPercent = 91.46;
	CHECK(has(toEventJson("x", r), "\"percent\":96.27"));
	CHECK(has(toEventJson("x", r), "\"converged_percent\":91.46"));
	CHECK(near(parseConvergedPercent("rend progr: 96.27% of image converged"), 96.27));
	std::setlocale(LC_ALL, "C");
}

int main() {
	testWidePath();
	testLocaleIndependence();
	testLogTail();
	testParseLabel();
	testElapsed();
	testLog();
	testPercentOf();
	testJson();
	if (g_failures) {
		std::fprintf(stderr, "%d failure(s)\n", g_failures);
		return 1;
	}
	std::printf("all IrayProgress tests passed\n");
	return 0;
}
