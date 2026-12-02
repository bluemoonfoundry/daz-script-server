#pragma once
// Fork-only (BlackByteDE): POST /geometry/frames — deformed figure vertices for
// a list of frames as a binary float32 payload. Kept in its own files so the
// upstream sources only gain a handful of wiring lines.
//
// Request (JSON):
//   {
//     "frames":     [int, ...],          required, non-empty
//     "node":       "name or label",     optional; default = first figure
//                                        (DzSkeleton without follow target)
//     "indices":    [int, ...],          optional vertex subset
//     "surfaces":   ["Face", ...],       optional; adds every vertex of the
//                                        surfaces' facets to the subset
//     "bones":      ["lHand", ...],      optional; world-space bone origins
//     "resolution": "base" | "current",  optional, default "base"; "base"
//                                        switches Resolution Level to Base
//                                        only if the cached mesh is not
//                                        already the base cage (rare; ~1 s)
//     "sceneUpdate": true,               optional; false skips the final
//                                        Scene update (~130 ms on a dressed
//                                        figure) — for back-to-back calls,
//                                        let only the last one update
//     "channels":   [spec, ...],         optional override channels, each
//                                        {"bone": "lIndex2", "property": "XRotate"},
//                                        {"node": "name/label", "property": p},
//                                        {"morph": "name/label"} or
//                                        {"property": p} on the figure;
//                                        properties match name, then label
//     "values":     [[number, ...], ...] required with channels: one override
//                                        set per row, one value per channel
//     "vertices":   true                 optional; false returns bone origins
//                                        only (numVerts = 0, needs "bones",
//                                        no indices/surfaces) and skips the
//                                        mesh deformation, for pure bone IK
//   }
//   Without indices/surfaces all vertices are returned.
//
//   Override sets: every frame is evaluated once per set, with the set's
//   values written to the channels' own (local) value at that frame's time —
//   ERC and limits apply as when set from DazScript. Before the next frame
//   each channel is restored: a key that existed gets its value back, a key
//   the override created is deleted, a channel without keys loses the keys
//   again and gets its value back. Restores that cannot be verified (key
//   count or value differ afterwards) are counted in the v2 header.
//
// Response 200 (application/octet-stream, little-endian):
//   char    magic[4]   "DZGF"
//   uint32  version    1 without override sets, 2 with
//   uint32  numFrames
//   uint32  numVerts   vertices per evaluation (subset size if a subset was given)
//   uint32  numBones
//   uint32  flags      bit 0: index section present, bit 1: override sets
//   uint32  numSets    v2: override sets per frame (v1: 0, reserved)
//   uint32  mismatches v2: channel restores that could not be verified
//                      (should be 0; v1: 0, reserved)
//   int32   frames[numFrames]
//   uint32  indices[numVerts]                    only if flags & 1
//   v1: float32 verts[numFrames][numVerts][3]
//       float32 bones[numFrames][numBones][3]
//   v2: float32 verts[numFrames][numSets][numVerts][3]
//       float32 bones[numFrames][numSets][numBones][3]
// Errors are the usual JSON error body. Requests over MAX_FRAMES frames,
// MAX_CHANNELS channels or MAX_EVALUATIONS frame × set evaluations, or whose
// payload would exceed MAX_OUTPUT_BYTES, are rejected with 400 INVALID_FIELD
// before any buffer is allocated or any channel is touched.
//
// Per frame only the figure is evaluated (setFrame + forceCacheUpdate), not the
// whole scene; the original frame and resolution level are restored afterwards
// followed by one Scene update (unless sceneUpdate is false). Channel overrides
// (harvested from the BlackByteDE fork, 9506cd4) are restored per frame.
// "vertices": false (fork 319b515) skips forceCacheUpdate and the mesh read;
// the layout is unchanged, the vertex sections are just empty.

#include <QtCore/qobject.h>
#include <QtCore/qbytearray.h>
#include "DzScriptServerPane.h"  // HttpResult + its metatype, IRequestHandler

// Lives on the main thread; reached through callOnMainThread().
class GeometryExporter : public QObject {
	Q_OBJECT
public:
	explicit GeometryExporter(QObject* parent = nullptr) : QObject(parent) {}
	// Upper bounds for one request (W12). Evaluation runs on the main thread,
	// so these also bound how long one request can hold Studio.
	static const int     MAX_FRAMES       = 10000;
	static const int     MAX_CHANNELS     = 1000;
	static const int     MAX_EVALUATIONS  = 10000;  // frames × override sets
	static const quint64 MAX_OUTPUT_BYTES = 512ull * 1024 * 1024;
	// 200 → binary payload, anything else → JSON error body.
	Q_INVOKABLE HttpResult exportFrames(const QByteArray& jsonBody);
};

class GeometryFramesHandler : public IRequestHandler {
public:
	// Must be constructed on the main thread (the exporter's thread affinity).
	explicit GeometryFramesHandler(DzScriptServerPane* pane);
	~GeometryFramesHandler() override;
	void handle(HttpContext& ctx) override;
private:
	DzScriptServerPane* m_pPane;
	GeometryExporter*   m_pExporter;
};
