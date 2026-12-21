#include "IrayProgress.h"

#include <algorithm>
#include <cctype>
#include <cstdio>
#include <cmath>
#include <cstdlib>
#include <fstream>

namespace IrayProgress {

namespace {

std::string lower(std::string s) {
	std::transform(s.begin(), s.end(), s.begin(),
		[](unsigned char c) { return static_cast<char>(std::tolower(c)); });
	return s;
}

std::string trim(const std::string& s) {
	size_t b = 0, e = s.size();
	while (b < e && std::isspace(static_cast<unsigned char>(s[b]))) ++b;
	while (e > b && std::isspace(static_cast<unsigned char>(s[e - 1]))) --e;
	return s.substr(b, e - b);
}

std::string jsonEscape(const std::string& s) {
	std::string out;
	for (unsigned char c : s) {
		switch (c) {
		case '"': out += "\\\""; break;
		case '\\': out += "\\\\"; break;
		case '\n': out += "\\n"; break;
		case '\r': out += "\\r"; break;
		case '\t': out += "\\t"; break;
		default:
			if (c < 0x20) {
				char buf[8];
				std::snprintf(buf, sizeof buf, "\\u%04x", c);
				out += buf;
			} else {
				out += static_cast<char>(c);
			}
		}
	}
	return out;
}

std::string fixed2(double v) {
	// Locale-independent: integer math only (no snprintf/to_chars).
	const bool neg = v < 0;
	long long h = std::llround((neg ? -v : v) * 100.0); // hundredths
	std::string out = std::to_string(h / 100);
	const int frac = static_cast<int>(h % 100);
	out += '.';
	out += static_cast<char>('0' + frac / 10);
	out += static_cast<char>('0' + frac % 10);
	return (neg && h != 0) ? "-" + out : out;
}

} // namespace

bool parseLabel(const std::string& text, std::string& phase, int& iteration) {
	const std::string t = trim(text);
	if (lower(t.substr(0, 4)) != "iray") return false;
	const size_t open = t.find('(', 4);
	if (open == std::string::npos || !trim(t.substr(4, open - 4)).empty()) return false;
	const size_t close = t.find(')', open);
	if (close == std::string::npos) return false;
	const std::string name = trim(t.substr(open + 1, close - open - 1));
	if (name.empty()) return false;
	const size_t colon = t.find(':', close);
	if (colon == std::string::npos) return false;
	const std::string detail = trim(t.substr(colon + 1));

	if (lower(name) == "iteration") {
		if (detail.empty() || !std::isdigit(static_cast<unsigned char>(detail[0]))) return false;
		iteration = std::atoi(detail.c_str());
		phase = name;
		return true;
	}
	phase = detail.empty() ? name : name + ": " + detail;
	return true;
}

int parseElapsedSeconds(const std::string& text) {
	const std::string t = lower(text);
	const std::string key = "elapsed time";
	size_t pos = t.find(key);
	if (pos == std::string::npos) return -1;
	pos += key.size();
	long total = 0;
	bool any = false;
	while (pos < t.size()) {
		while (pos < t.size() && !std::isdigit(static_cast<unsigned char>(t[pos]))) ++pos;
		if (pos >= t.size()) break;
		long n = 0;
		while (pos < t.size() && std::isdigit(static_cast<unsigned char>(t[pos])))
			n = n * 10 + (t[pos++] - '0');
		while (pos < t.size() && std::isspace(static_cast<unsigned char>(t[pos]))) ++pos;
		const size_t start = pos;
		while (pos < t.size() && std::isalpha(static_cast<unsigned char>(t[pos]))) ++pos;
		const std::string unit = t.substr(start, pos - start);
		if (unit.compare(0, 4, "hour") == 0) total += n * 3600;
		else if (unit.compare(0, 3, "min") == 0) total += n * 60;
		else if (unit.compare(0, 3, "sec") == 0) total += n;
		else continue; // unknown word: skip
		any = true;
	}
	return any ? static_cast<int>(total) : -1;
}

double parseConvergedPercent(const std::string& logLine) {
	const std::string t = lower(logLine);
	const size_t tail = t.find("% of image converged");
	if (tail == std::string::npos) return -1;
	size_t b = tail;
	while (b > 0 && (std::isdigit(static_cast<unsigned char>(t[b - 1])) || t[b - 1] == '.')) --b;
	if (b == tail) return -1;
	double v = 0;
	// Locale-independent decimal parse: digits, optional '.', digits.
	size_t i = b;
	double whole = 0, frac = 0, scale = 1;
	bool digits = false;
	for (; i < tail && std::isdigit(static_cast<unsigned char>(t[i])); ++i) {
		whole = whole * 10 + (t[i] - '0');
		digits = true;
	}
	if (i < tail && t[i] == '.') {
		++i;
		for (; i < tail && std::isdigit(static_cast<unsigned char>(t[i])); ++i) {
			scale /= 10;
			frac += (t[i] - '0') * scale;
			digits = true;
		}
	}
	if (!digits || i != tail) return -1;
	v = whole + frac;
	return v;
}

bool isConvergenceReached(const std::string& logLine) {
	return lower(logLine).find("convergence threshold reached") != std::string::npos;
}

double percentOf(double convergedPercent, double target) {
	if (convergedPercent <= 0 || target <= 0) return -1;
	return std::min(100.0, convergedPercent / target * 100.0);
}

std::string toEventJson(const std::string& requestId, const Reading& r) {
	std::string j = "{\"request_id\":\"" + jsonEscape(requestId) + "\"";
	j += ",\"percent\":" + (r.percent < 0 ? std::string("0") : fixed2(r.percent));
	if (!r.phase.empty()) j += ",\"phase\":\"" + jsonEscape(r.phase) + "\"";
	if (r.iteration >= 0) j += ",\"iteration\":" + std::to_string(r.iteration);
	if (r.elapsedS >= 0) j += ",\"elapsed_s\":" + std::to_string(r.elapsedS);
	if (r.convergedPercent >= 0) j += ",\"converged_percent\":" + fixed2(r.convergedPercent);
	return j + "}";
}

LogTail::LogTail(const std::string& path) : m_path(path) { open(); }

LogTail::LogTail(const std::wstring& path) : m_path(path) { open(); }

void LogTail::open() {
	std::ifstream f(m_path, std::ios::binary | std::ios::ate);
	if (!f) {
		m_dead = true;
		return;
	}
	m_offset = static_cast<long long>(f.tellg());
}

double LogTail::latestConverged() {
	if (m_dead) return m_last;
	std::ifstream f(m_path, std::ios::binary | std::ios::ate);
	if (!f) {
		m_dead = true;
		return m_last;
	}
	const long long size = static_cast<long long>(f.tellg());
	if (size < m_offset) {
		m_dead = true;
		return m_last;
	}
	if (size == m_offset) return m_last;

	std::string chunk(static_cast<size_t>(size - m_offset), '\0');
	f.seekg(static_cast<std::streamoff>(m_offset));
	f.read(&chunk[0], static_cast<std::streamsize>(chunk.size()));
	chunk.resize(static_cast<size_t>(f.gcount()));
	m_offset += static_cast<long long>(chunk.size());

	m_partial += chunk;
	size_t start = 0, nlPos;
	while ((nlPos = m_partial.find('\n', start)) != std::string::npos) {
		const double v = parseConvergedPercent(m_partial.substr(start, nlPos - start));
		if (v >= 0) m_last = v;
		start = nlPos + 1;
	}
	m_partial.erase(0, start);
	return m_last;
}

} // namespace IrayProgress
