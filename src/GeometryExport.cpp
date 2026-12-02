// Fork-only (BlackByteDE): POST /geometry/frames — see GeometryExport.h.
#include "GeometryExport.h"
#include "JsonStd.h"
#include "ErrorResponse.h"
#include "MainThreadCall.h"

#include <cstring>
#include <vector>

#include <dzscene.h>
#include <dzskeleton.h>
#include <dzbone.h>
#include <dzobject.h>
#include <dzshape.h>
#include <dzfacetmesh.h>
#include <dzfacegroup.h>
#include <dzface.h>
#include <dzintproperty.h>
#include <dzfloatproperty.h>
#include <dzmorph.h>
#include <dzvec3.h>

#include <cmath>
#include <set>

#include <QtCore/qvariant.h>
#include <QtCore/qstringlist.h>
#include <QtCore/qmetaobject.h>

namespace {

HttpResult jsonError(ErrorCode code, const QString& detail)
{
	const std::string body = ErrorResponse::build(code, detail.toUtf8().constData());
	return HttpResult(ErrorResponse::httpStatus(code), stdToQBA(body));
}

DzSkeleton* findFigure(const QString& nameOrLabel)
{
	if (!nameOrLabel.isEmpty()) {
		DzNode* node = dzScene->findNode(nameOrLabel);
		if (!node) node = dzScene->findNodeByLabel(nameOrLabel);
		return qobject_cast<DzSkeleton*>(node);
	}
	// Same default as the DazScript tools: first figure that is not fitted to another.
	for (int i = 0; i < dzScene->getNumSkeletons(); ++i) {
		DzSkeleton* skel = dzScene->getSkeleton(i);
		if (skel && !skel->getFollowTarget()) return skel;
	}
	return nullptr;
}

bool isJsonNumber(const QVariant& v)
{
	const QVariant::Type t = v.type();
	return t == QVariant::Int || t == QVariant::UInt || t == QVariant::LongLong
		|| t == QVariant::ULongLong || t == QVariant::Double;
}

// Channel spec → float property: {"bone": b, "property": p}, {"node": n,
// "property": p}, {"morph": m} or {"property": p} on the figure itself.
// Properties and morphs match by name first, then by label.
DzFloatProperty* findChannel(DzSkeleton* fig, const QVariantMap& spec, QString& err)
{
	if (spec.contains("morph")) {
		const QString morph = spec.value("morph").toString();
		if (DzObject* obj = fig->getObject()) {
			// getValueChannel() exists in both SDKs (SDK 6 adds getValueControl()).
			if (DzMorph* m = qobject_cast<DzMorph*>(obj->findModifier(morph)))
				if (m->getValueChannel()) return m->getValueChannel();
			for (int i = 0; i < obj->getNumModifiers(); ++i) {
				DzMorph* m = qobject_cast<DzMorph*>(obj->getModifier(i));
				if (m && m->getValueChannel() && m->getValueChannel()->getLabel() == morph)
					return m->getValueChannel();
			}
		}
		err = "morph not found: " + morph;
		return nullptr;
	}
	DzElement* owner = fig;
	if (spec.contains("bone")) {
		owner = fig->findBone(spec.value("bone").toString());
		if (!owner) { err = "bone not found: " + spec.value("bone").toString(); return nullptr; }
	} else if (spec.contains("node")) {
		const QString name = spec.value("node").toString();
		DzNode* node = dzScene->findNode(name);
		if (!node) node = dzScene->findNodeByLabel(name);
		if (!node) { err = "node not found: " + name; return nullptr; }
		owner = node;
	}
	const QString name = spec.value("property").toString();
	if (name.isEmpty()) { err = "channel needs \"morph\" or \"property\""; return nullptr; }
	DzProperty* prop = owner->findProperty(name);
	if (!prop) prop = owner->findPropertyByLabel(name);
	DzFloatProperty* fp = qobject_cast<DzFloatProperty*>(prop);
	if (!fp) err = QString("float property not found: %1 on %2").arg(name, owner->getLabel());
	return fp;
}

// Sets channel values at one scene time without leaving a trace, restoring on
// destruction (also on an early error return): an existing key at that time
// gets its value back, a key the override created is deleted, a channel with
// no keys loses the keys again and gets its value back (Studio 6 keys a
// channel on any setValue()).
class ChannelOverrides {
public:
	// mismatches counts channels whose restore could not be verified (key count
	// or value differ) — reported in the v2 header so a client notices.
	ChannelOverrides(const std::vector<DzFloatProperty*>& props, DzTime tm, quint32& mismatches)
		: m_tm(tm), m_mismatches(mismatches), m_applied(false)
	{
		m_state.reserve(props.size());
		for (DzFloatProperty* p : props) {
			State s;
			s.prop     = p;
			s.numKeys  = p->getNumKeys();
			int idx    = -1;
			s.keyAtTm  = s.numKeys > 0 && p->isKey(tm, idx);
			s.oldValue = s.keyAtTm ? p->getKeyValue(idx) : p->getLocalValue(tm);
			m_state.push_back(s);
		}
	}
	~ChannelOverrides()
	{
		if (!m_applied) return;
		for (const State& s : m_state) {
			DzFloatProperty* p = s.prop;
			int idx = -1;
			if (s.numKeys == 0) {
				p->deleteAllKeys();
				// Studio 4 may have changed the static value instead of keying.
				if (p->getLocalValue(m_tm) != s.oldValue) {
					p->setValue((float)s.oldValue);
					if (p->getNumKeys() > 0) p->deleteAllKeys();
				}
			} else if (s.keyAtTm) {
				if (p->isKey(m_tm, idx)) p->setKeyValue(idx, (float)s.oldValue);
			} else if (p->isKey(m_tm, idx)) {
				p->deleteKeys(idx, idx);
			}
			if (p->getNumKeys() != s.numKeys || p->getLocalValue(m_tm) != s.oldValue)
				++m_mismatches;
		}
	}
	void apply(const std::vector<float>& values)
	{
		m_applied = true;
		for (size_t i = 0; i < m_state.size(); ++i) {
			DzFloatProperty* p = m_state[i].prop;
			int idx = -1;
			if (m_state[i].numKeys == 0)  p->setValue(values[i]);
			else if (p->isKey(m_tm, idx)) p->setKeyValue(idx, values[i]);
			else                          p->setValue(m_tm, values[i]);
		}
	}
private:
	struct State {
		DzFloatProperty* prop;
		int              numKeys;
		bool             keyAtTm;
		double           oldValue;
	};
	DzTime             m_tm;
	quint32&           m_mismatches;
	bool               m_applied;
	std::vector<State> m_state;
};

// Restores frame and resolution level however exportFrames() leaves.
struct SceneStateGuard {
	int            frame;
	DzIntProperty* resolution;
	int            resolutionValue;
	bool           sceneUpdate;
	~SceneStateGuard() {
		if (resolution) resolution->setValue(resolutionValue);
		dzScene->setFrame(frame);
		if (sceneUpdate) dzScene->update();
	}
};

// magic + version + numFrames + numVerts + numBones + flags + reserved[2]
const quint64 HEADER_BYTES = 32;

template <typename T>
void append(QByteArray& out, const T& value)
{
	out.append(reinterpret_cast<const char*>(&value), (int)sizeof(T));
}

} // namespace

HttpResult GeometryExporter::exportFrames(const QByteArray& jsonBody)
{
	QVariantMap body;
	std::string parseErr;
	if (!JsonStd::parseObject(jsonBody, body, parseErr))
		return jsonError(ErrorCode::INVALID_JSON, QString::fromUtf8(parseErr.c_str()));
	if (!dzScene)
		return jsonError(ErrorCode::INTERNAL_ERROR, "dzScene is null");

	// ── Parse request ────────────────────────────────────────────────────────
	const QVariantList frameList = body.value("frames").toList();
	if (frameList.isEmpty())
		return jsonError(ErrorCode::MISSING_FIELD, "frames");
	if (frameList.size() > GeometryExporter::MAX_FRAMES)
		return jsonError(ErrorCode::INVALID_FIELD,
			QString("too many frames: %1 (max %2)").arg(frameList.size()).arg(GeometryExporter::MAX_FRAMES));
	std::vector<qint32> frames;
	frames.reserve(frameList.size());
	for (const QVariant& f : frameList) frames.push_back((qint32)f.toInt());

	const QString resolutionMode = body.value("resolution", "base").toString();
	if (resolutionMode != "base" && resolutionMode != "current")
		return jsonError(ErrorCode::INVALID_FIELD, "resolution must be \"base\" or \"current\"");

	DzSkeleton* fig = findFigure(body.value("node").toString());
	if (!fig)
		return jsonError(ErrorCode::INVALID_FIELD, "figure not found: " + body.value("node").toString());
	DzObject* obj = fig->getObject();
	DzShape*  shape = obj ? obj->getCurrentShape() : nullptr;
	if (!shape)
		return jsonError(ErrorCode::INVALID_FIELD, "figure has no geometry: " + fig->getLabel());

	std::vector<DzBone*> bones;
	for (const QVariant& b : body.value("bones").toList()) {
		DzBone* bone = fig->findBone(b.toString());
		if (!bone) return jsonError(ErrorCode::INVALID_FIELD, "bone not found: " + b.toString());
		bones.push_back(bone);
	}

	// Override sets: one row of values per set, one value per channel.
	const QVariantList channelList = body.value("channels").toList();
	const QVariantList valueRows   = body.value("values").toList();
	if (channelList.isEmpty() != valueRows.isEmpty())
		return jsonError(ErrorCode::INVALID_FIELD, "\"channels\" and \"values\" must be given together");
	if (channelList.size() > GeometryExporter::MAX_CHANNELS)
		return jsonError(ErrorCode::INVALID_FIELD,
			QString("too many channels: %1 (max %2)").arg(channelList.size()).arg(GeometryExporter::MAX_CHANNELS));
	if ((quint64)frames.size() * (quint64)(valueRows.isEmpty() ? 1 : valueRows.size())
			> (quint64)GeometryExporter::MAX_EVALUATIONS)
		return jsonError(ErrorCode::INVALID_FIELD,
			QString("too many evaluations: %1 frames x %2 sets (max %3)")
				.arg(frames.size()).arg(valueRows.size()).arg(GeometryExporter::MAX_EVALUATIONS));
	std::vector<DzFloatProperty*> channels;
	std::set<DzFloatProperty*> seenChannels;
	for (int i = 0; i < channelList.size(); ++i) {
		QString err;
		DzFloatProperty* p = findChannel(fig, channelList[i].toMap(), err);
		if (!p) return jsonError(ErrorCode::INVALID_FIELD, QString("channels[%1]: %2").arg(i).arg(err));
		if (!seenChannels.insert(p).second)
			return jsonError(ErrorCode::INVALID_FIELD, QString("channels[%1]: duplicate channel").arg(i));
		channels.push_back(p);
	}
	std::vector<std::vector<float>> sets;
	sets.reserve(valueRows.size());
	for (int r = 0; r < valueRows.size(); ++r) {
		const QVariantList row = valueRows[r].toList();
		if (row.size() != (int)channels.size())
			return jsonError(ErrorCode::INVALID_FIELD,
				QString("values[%1] has %2 entries, expected %3").arg(r).arg(row.size()).arg(channels.size()));
		std::vector<float> vals;
		vals.reserve(row.size());
		for (const QVariant& v : row) {
			const double d = v.toDouble();
			if (!isJsonNumber(v) || !std::isfinite(d))
				return jsonError(ErrorCode::INVALID_FIELD, QString("values[%1]: not a finite number").arg(r));
			vals.push_back((float)d);
		}
		sets.push_back(vals);
	}
	const bool   hasSets       = !sets.empty();
	const size_t evalsPerFrame = hasSets ? sets.size() : 1;

	// Bones only (harvested from the BlackByteDE fork, 319b515): getWSPos()
	// evaluates the joint chain on its own, so skipping forceCacheUpdate and the
	// mesh read saves the deformation (~0.2 s per evaluation on a dressed figure).
	bool withVerts = true;
	if (body.contains("vertices")) {
		const QVariant v = body.value("vertices");
		if (v.type() != QVariant::Bool)
			return jsonError(ErrorCode::INVALID_FIELD, "\"vertices\" must be true or false");
		withVerts = v.toBool();
	}
	if (!withVerts && bones.empty())
		return jsonError(ErrorCode::INVALID_FIELD, "\"vertices\": false needs \"bones\"");

	// Vertex subset: explicit indices first, then the surfaces' facet vertices,
	// each vertex once, in first-seen order.
	DzFacetMesh* baseMesh = qobject_cast<DzFacetMesh*>(shape->getGeometry());
	const int baseVerts = baseMesh ? baseMesh->getNumVertices() : 0;
	std::vector<quint32> subset;
	const QVariantList indexList   = body.value("indices").toList();
	const QStringList  surfaceList = body.value("surfaces").toStringList();
	const bool hasSubset = !indexList.isEmpty() || !surfaceList.isEmpty();
	if (hasSubset && !withVerts)
		return jsonError(ErrorCode::INVALID_FIELD, "\"indices\"/\"surfaces\" need \"vertices\": true");
	if (hasSubset) {
		if (!baseMesh)
			return jsonError(ErrorCode::INTERNAL_ERROR, "figure geometry is not a facet mesh");
		std::vector<char> seen(baseVerts, 0);
		auto add = [&](int idx) {
			if (idx >= 0 && idx < baseVerts && !seen[idx]) { seen[idx] = 1; subset.push_back((quint32)idx); }
		};
		for (const QVariant& v : indexList) {
			const int idx = v.toInt();
			if (idx < 0 || idx >= baseVerts)
				return jsonError(ErrorCode::INVALID_FIELD, QString("vertex index out of range: %1").arg(idx));
			add(idx);
		}
		const DzFacet* facets = baseMesh->getFacetsPtr();
		for (const QString& name : surfaceList) {
			DzMaterialFaceGroup* grp = baseMesh->findMaterialGroup(name);
			if (!grp) return jsonError(ErrorCode::INVALID_FIELD, "surface not found: " + name);
			for (int i = 0; i < grp->count(); ++i) {
				const DzFacet& f = facets[grp->getIndex(i)];
				add(f.m_vertIdx[0]); add(f.m_vertIdx[1]); add(f.m_vertIdx[2]);
				if (f.m_vertIdx[3] >= 0) add(f.m_vertIdx[3]);
			}
		}
	}

	// ── Evaluate frames ──────────────────────────────────────────────────────
	SceneStateGuard guard;
	guard.frame           = dzScene->getFrame();
	guard.resolution      = nullptr;
	guard.resolutionValue = 0;
	guard.sceneUpdate     = body.value("sceneUpdate", true).toBool();
	if (withVerts && resolutionMode == "base" && baseMesh) {
		// The cached geometry is usually the base cage even at "High Resolution"
		// (SubD is applied later), and toggling the level costs ~1 s of
		// re-evaluation — so only switch when the vertex count says we must.
		dzScene->setFrame(frames[0]);
		obj->forceCacheUpdate(fig);
		DzVertexMesh* probe = obj->getCachedGeom();
		if (!probe || probe->getNumVertices() != baseVerts) {
			DzIntProperty* res = qobject_cast<DzIntProperty*>(shape->findPropertyByLabel("Resolution Level"));
			if (res) {
				guard.resolution      = res;
				guard.resolutionValue = res->getValue();
				res->setValue(0);
			}
		}
	}

	quint32 numVerts = 0;
	int     frameVerts = 0;
	quint32 restoreMismatches = 0;
	QString sizeError;
	const quint64 evals = (quint64)frames.size() * evalsPerFrame;
	QByteArray vertData, boneData;
	// Size the whole payload in 64-bit math before allocating anything: this
	// runs on the main thread, and an oversized request must not exhaust memory
	// or overflow the int sizes QByteArray takes (W12). Returns false if too big.
	auto reserveOutput = [&]() -> bool {
		const quint64 vertBytes = evals * numVerts * sizeof(DzPnt3);
		const quint64 boneBytes = evals * bones.size() * 3 * sizeof(DzVec3::m_x);
		const quint64 total = HEADER_BYTES + (quint64)frames.size() * sizeof(qint32)
			+ (quint64)subset.size() * sizeof(quint32) + vertBytes + boneBytes;
		if (total > GeometryExporter::MAX_OUTPUT_BYTES) {
			sizeError = QString("output would be %1 bytes (max %2); request fewer frames, sets or a vertex subset")
				.arg(total).arg(GeometryExporter::MAX_OUTPUT_BYTES);
			return false;
		}
		vertData.reserve((int)vertBytes);
		boneData.reserve((int)boneBytes);
		return true;
	};
	// Without vertices numVerts stays 0, so the size is known before any channel is touched.
	if (!withVerts && !reserveOutput())
		return jsonError(ErrorCode::INVALID_FIELD, sizeError);
	for (size_t k = 0; k < frames.size(); ++k) {
		dzScene->setFrame(frames[k]);
		// Restores this frame's channels before the next setFrame (or on error).
		ChannelOverrides overrides(channels, dzScene->getTime(), restoreMismatches);
		for (size_t s = 0; s < evalsPerFrame; ++s) {
			if (hasSets) overrides.apply(sets[s]);
			if (withVerts) {
				obj->forceCacheUpdate(fig);
				DzVertexMesh* mesh = obj->getCachedGeom();
				if (!mesh)
					return jsonError(ErrorCode::INTERNAL_ERROR, "no cached geometry");
				const int     n   = mesh->getNumVertices();
				const DzPnt3* pts = mesh->getVerticesPtr();
				if (k == 0 && s == 0) {
					if (resolutionMode == "base" && baseMesh && n != baseVerts)
						return jsonError(ErrorCode::INTERNAL_ERROR,
							QString("cached mesh has %1 vertices, base mesh %2").arg(n).arg(baseVerts));
					if (hasSubset && n < baseVerts)
						return jsonError(ErrorCode::INTERNAL_ERROR, "cached mesh smaller than base mesh");
					frameVerts = n;
					numVerts   = hasSubset ? (quint32)subset.size() : (quint32)n;
					if (!reserveOutput())
						return jsonError(ErrorCode::INVALID_FIELD, sizeError);
				} else if (n != frameVerts) {
					return jsonError(ErrorCode::INTERNAL_ERROR, "vertex count changed between evaluations");
				}
				if (hasSubset) {
					for (quint32 idx : subset)
						vertData.append(reinterpret_cast<const char*>(pts[idx]), (int)sizeof(DzPnt3));
				} else {
					vertData.append(reinterpret_cast<const char*>(pts), n * (int)sizeof(DzPnt3));
				}
			}
			for (DzBone* bone : bones) {
				const DzVec3 p = bone->getWSPos();
				append(boneData, p.m_x); append(boneData, p.m_y); append(boneData, p.m_z);
			}
		}
	}
	if (hasSets && withVerts) {
		// The cache still holds the last override set; re-evaluate the restored
		// state so later readers (and sceneUpdate=false callers) see the scene as it was.
		// Bones-only calls never wrote override values into the cache, so skip it.
		obj->forceCacheUpdate(fig);
	}

	// ── Assemble payload ─────────────────────────────────────────────────────
	QByteArray out;
	out.reserve((int)(HEADER_BYTES + frames.size() * sizeof(qint32) + subset.size() * sizeof(quint32))
		+ vertData.size() + boneData.size());
	out.append("DZGF", 4);
	append(out, (quint32)(hasSets ? 2 : 1));
	append(out, (quint32)frames.size());
	append(out, numVerts);
	append(out, (quint32)bones.size());
	append(out, (quint32)((hasSubset ? 1 : 0) | (hasSets ? 2 : 0)));
	append(out, (quint32)(hasSets ? sets.size() : 0));
	append(out, restoreMismatches);
	out.append(reinterpret_cast<const char*>(frames.data()), (int)(frames.size() * sizeof(qint32)));
	if (hasSubset)
		out.append(reinterpret_cast<const char*>(subset.data()), (int)(subset.size() * sizeof(quint32)));
	out.append(vertData);
	out.append(boneData);
	return HttpResult(200, out);
}

// ─── HTTP handler (worker thread) ────────────────────────────────────────────

GeometryFramesHandler::GeometryFramesHandler(DzScriptServerPane* pane)
	: m_pPane(pane), m_pExporter(new GeometryExporter()) {}

GeometryFramesHandler::~GeometryFramesHandler()
{
	m_pExporter->deleteLater();
}

void GeometryFramesHandler::handle(HttpContext& ctx)
{
	const QByteArray bodyBytes(ctx.body.c_str(), (int)ctx.body.size());
	GeometryExporter* exporter = m_pExporter;
	callOnMainThread(m_pPane, ctx, m_pPane->mainThreadQueueTimeoutSec(),
		[exporter, bodyBytes](DzScriptServerPane*) { return exporter->exportFrames(bodyBytes); });
	if (ctx.responseStatus == 200)
		ctx.responseContentType = "application/octet-stream";
}

#include "moc_GeometryExport.cpp"
