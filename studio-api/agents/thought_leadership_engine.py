from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import timezone
import logging
import re
from typing import TypedDict
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import JSON, Column, DateTime, String, Table, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from agents import ideation_agent
import publishing
import store
import vectors


MODES = ("Ignored Topics", "Future Trends", "Misconceptions", "Contrarian Insights", "Technology Radar", "Predictions", "Architecture Shifts")
RADAR = ("Emerging", "Growing", "Established", "Declining")
HORIZONS = (3, 6, 12, 24)
WEIGHTS = {"innovation_score": 25, "future_relevance": 20, "business_impact_score": 20,
           "architecture_impact_score": 15, "content_gap_score": 10, "originality_score": 10}


@dataclass(frozen=True)
class Lens:
    name: str
    patterns: str
    business: str
    architecture: str
    assumption: str
    alternative: str
    measure: str
    importance: int


LENSES = (
    Lens("Security", r"secur|identit|permission|access control|credential|privileg", "Operational trust and breach exposure could determine which deployments gain approval.",
         "Make trust boundaries, ownership, and revocation explicit at each integration point.", "A shared identity is sufficient as integrations multiply", "Give each integration the narrowest viable identity and compare the operational cost", "Revocation time and the permissions exercised by a failed or misdirected operation", 91),
    Lens("Cost", r"cost|budget|pricing|latency|throughput|inference|performance", "Unit cost and tail latency could shift which workloads are financially useful.",
         "Separate workload classes and capture cost, latency, and quality at the routing boundary.", "A single default implementation is economical for all workloads", "Route by workload requirements before scaling the default path", "Cost per successful operation, quality at the same error budget, and p95 latency", 86),
    Lens("Risk", r"fail|reliab|recover|retry|eval|hallucinat|fallback|accuracy", "Recovery effort and the impact of repeat failures can change the business case.",
         "Design recoverable state, explicit failure budgets, and checkpoints around irreversible work.", "Adding automation improves reliability by default", "Start with a bounded workflow and add autonomy only where recovery is demonstrable", "Recovery time, repeat failures, and successful rollback under the same workload", 89),
    Lens("Governance", r"govern|audit|complian|privacy|regulat|accountab|policy", "Approval and audit costs may grow faster than the number of deployed systems.",
         "Keep versioned decision records, control points, and accountable ownership visible in the architecture.", "Governance can be added once the implementation reaches scale", "Capture decisions and ownership from the first pilot", "Time to reconstruct a decision and the share of operations with a clear owner", 90),
    Lens("Architecture", r"architect|integrat|protocol|interface|workflow|agent|distributed|adoption|platform", "Coordination costs may move from individual teams to shared platform owners.",
         "Treat contracts, lifecycle boundaries, and operator responsibilities as separate design decisions.", "A more capable platform makes architecture boundaries less important", "Keep a narrow interface and compare the complexity against the simpler baseline", "Integration churn, dependency failures, and time to change a cross-team contract", 83),
    Lens("Enterprise", r"enterprise|migration|legacy|team|skills?|rollout|process|ecosystem", "Training and migration capacity could constrain adoption more than feature availability.",
         "Use incremental migration boundaries and assign who will operate each transitional state.", "A successful pilot can be rolled out uniformly", "Roll out by workload and team context before standardizing", "Migration effort, support load, and adoption by workload class", 80),
)

FRAMEWORKS = {
    "What changed?": "STYLE_NG", "What most teams are missing?": "STYLE_CASSIE", "Unexpected consequence": "STYLE_HACKERNOON",
    "Future prediction": "STYLE_KARPATHY", "Architecture implications": "STYLE_FOWLER", "Enterprise impact": "STYLE_CASSIE",
    "Risk analysis": "STYLE_CASSIE", "Cost analysis": "STYLE_CASSIE", "Security implications": "STYLE_KOIRALA",
    "Governance implications": "STYLE_FOWLER",
}
LENS_FRAMEWORK = {"Security": "Security implications", "Cost": "Cost analysis", "Risk": "Risk analysis",
                  "Governance": "Governance implications", "Architecture": "Architecture implications", "Enterprise": "Enterprise impact"}
TEAM_IMPACTS = {
    "Security": "Teams may need to own identity lifecycle and permission reviews as integrations gain autonomy. Train operators to trace actions to principals.",
    "Cost": "Platform and finance teams may need shared workload budgets. Train owners to measure unit economics alongside service quality.",
    "Risk": "As automated work grows, operators may spend less time on routine execution and more on evaluating failures and rehearsing recovery.",
    "Governance": "Teams may need named owners for control evidence and exceptions. Train reviewers to reconstruct decisions from durable records.",
    "Architecture": "Ownership may shift from individual feature teams to shared platform teams. Train maintainers to manage contracts and failure boundaries.",
    "Enterprise": "Rollout ownership may need to span enablement, operations, and product. Train teams to validate readiness and measure migration friction.",
}


class ThoughtLeadershipIdea(TypedDict):
    id: str
    seed_id: str
    title: str
    category: str
    domain: str
    insight_type: str
    framework: str
    future_relevance: int
    innovation_score: int
    business_impact_score: int
    architecture_impact_score: int
    content_gap_score: int
    originality_score: int
    thought_leadership_score: int
    recommended_style: str
    executive_summary: str
    rationale: str
    predicted_impact: str
    business_relevance: str
    architecture_relevance: str
    second_order_impacts: dict[str, str]
    supporting_signals: list[dict]
    gap: dict
    trend_data: dict
    radar: str
    horizon_months: int | None
    confidence_score: int | None
    generated_date: str


batches = Table("studio_thought_batches", store.schema,
    Column("id", String(36), primary_key=True), Column("tenant", String(64), nullable=False, index=True),
    Column("created_at", DateTime(timezone=True), nullable=False), Column("status", String(16), nullable=False),
    Column("query", String(240), nullable=False), Column("result", JSON), Column("error", String(240)))
opportunities = Table("studio_thought_ideas", store.schema,
    Column("id", String(36), primary_key=True), Column("tenant", String(64), nullable=False, index=True),
    Column("card", JSON, nullable=False))


def _normalize(value):
    return max(0, min(100, round(value)))


def thought_score(scores):
    return _normalize(sum(weight * scores[key] for key, weight in WEIGHTS.items()) / 100)


def _terms(text):
    return set(re.findall(r"[a-z0-9]{3,}", text.casefold())) - {"the", "and", "what", "for", "from", "implications", "engineering", "with", "that"}


def _supported_url(url):
    return isinstance(url, str) and url.startswith("https://")


def _signal(row, origin):
    return {"title": row.get("title", "Reference"), "source": row.get("source") or origin, "url": row.get("url"),
            "kind": row.get("kind", "research"), "date": row.get("date") or row.get("retrieved_date"),
            "excerpt": (row.get("description") or row.get("excerpt") or "")[:1800], "origin": origin}


def _unique(rows):
    return list({row["url"].split("#", 1)[0].rstrip("/"): row for row in reversed(rows) if _supported_url(row.get("url"))}.values())[::-1]


def _activity(tenant):
    output = defaultdict(lambda: {"articles": 0, "published": 0, "metrics": Counter()})
    with store.engine.connect() as connection:
        jobs = select(store.jobs.c.id, store.jobs.c.input).where(store.jobs.c.tenant == tenant)
        picked = {row.id: row.input["thought_leadership_id"] for row in connection.execute(jobs) if row.input.get("thought_leadership_id")}
        for identifier in picked.values():
            output[identifier]["articles"] += 1
        publications = select(publishing.PUBLICATIONS.c.job_id, publishing.PUBLICATIONS.c.feedback).where(
            publishing.PUBLICATIONS.c.tenant == tenant, publishing.PUBLICATIONS.c.status == "published")
        for job_id, feedback in connection.execute(publications):
            if identifier := picked.get(job_id):
                output[identifier]["published"] += 1
                output[identifier]["metrics"].update(feedback or {})
    return output


class ThoughtLeadershipEngine:
    def analyze(self, tenant, seeds, query=""):
        active_terms = _terms(query)
        seeds = [seed for seed in seeds if not active_terms or active_terms & _terms(seed["title"] + " " + seed["category"])]
        observed = [seed for seed in seeds if seed["evidence"]]
        seeds = observed or seeds
        # Analyze independent subjects instead of repeating the highest-scoring category.
        picked = []
        counts = Counter()
        for seed in seeds:
            if counts[seed["category"]] >= 2:
                continue
            picked.append(seed)
            counts[seed["category"]] += 1
            if len(picked) == 8:
                break
        research_cache = {}
        qdrant_failed = False
        cards = []
        activity = _activity(tenant)
        for seed in picked:
            domain = seed["domain"]
            if domain not in research_cache:
                research_cache[domain] = store.knowledge_sources(tenant, domain=domain)[:15]
            subject = re.sub(r"^Engineering implications of\s+", "", seed["title"], flags=re.I)[:130].rstrip(".:?! ")
            if not subject:
                continue
            terms = _terms(subject)
            local = [_signal(row, "Research Agent") for row in research_cache[domain]
                     if len(terms & _terms(row["title"] + " " + row["excerpt"][:500])) >= min(2, max(1, len(terms)))]
            signals = [_signal(row, "Ideation trend evidence") for row in seed["evidence"]] + local[:4]
            if vectors.URL and not qdrant_failed and len(cards) < 24:
                try:
                    matched = vectors.index_and_search(tenant, domain, subject, [])[:3]
                    signals += [_signal(row, "Qdrant knowledge base") for row in matched
                                if len(terms & _terms(row["title"] + " " + row["excerpt"][:500])) >= min(2, max(1, len(terms)))]
                except Exception:
                    qdrant_failed = True
                    logging.warning("Thought Leadership retrieval unavailable; using ideation and editorial research evidence")
            signals = _unique(signals)
            direct = " ".join([subject, *(row["title"] + " " + row["excerpt"] for row in signals)])
            eligible = [lens for lens in LENSES if re.search(lens.patterns, direct, re.I)]
            primary = eligible[0] if eligible else LENSES[4]
            coverage = seed.get("competitor_patterns", {}).get("themes", {})
            sample_size = seed.get("competitor_patterns", {}).get("sample_size", 0)
            ignored = min(eligible or [primary], key=lambda lens: coverage.get({"Cost": "Cost management", "Risk": "Monitoring"}.get(lens.name, lens.name), 0))
            cases = [("Ignored Topics", ignored, LENS_FRAMEWORK[ignored.name]),
                     ("Future Trends", primary, "Future prediction"),
                     ("Technology Radar", primary, "What changed?"),
                     ("Architecture Shifts", primary, "Architecture implications")]
            supporting = [row for row in signals if row["kind"] in {"research", "official", "release"} and re.search(primary.patterns, row["title"] + " " + row["excerpt"], re.I)]
            if supporting:
                cases += [("Misconceptions", primary, "What most teams are missing?"), ("Contrarian Insights", primary, "Unexpected consequence")]
            if signals:
                cases += [("Predictions", primary, "Future prediction")]
            for mode, lens, framework in cases:
                for horizon in HORIZONS if mode == "Predictions" else [6 if mode == "Future Trends" else None]:
                    cards.append(self._compose(tenant, seed, subject, lens, mode, framework, horizon, signals, supporting, sample_size, coverage, activity))
        cards.sort(key=lambda card: (-card["thought_leadership_score"], card["title"]))
        return cards

    @staticmethod
    def _compose(tenant, seed, subject, lens, mode, framework, horizon, signals, supporting, sample_size, coverage, activity):
        based_on = supporting if mode in {"Misconceptions", "Contrarian Insights"} else signals
        distinct = len({row["source"] for row in based_on})
        official = sum(row["kind"] in {"research", "official", "release"} for row in based_on)
        label = {"Cost": "Cost management", "Risk": "Monitoring"}.get(lens.name, lens.name)
        covered = coverage.get(label) if label in coverage else None
        discussion = _normalize(100 * covered / sample_size) if sample_size and covered is not None else None
        importance = lens.importance if based_on else lens.importance - 15
        gap = max(0, importance - discussion) if discussion is not None else 0
        identifier = str(uuid5(NAMESPACE_URL, f"{tenant}:thought:{seed['id']}:{mode}:{lens.name}:{horizon}"))
        observed = activity[identifier]["metrics"]
        feedback = min(7, round(100 * sum(observed.get(key, 0) for key in ("likes", "shares", "comments", "clickthroughs")) / max(100, observed.get("views", 0))))
        lag = {3: 0, 6: 6, 12: 14, 24: 25}.get(horizon, 0)
        scores = {"innovation_score": _normalize(48 + min(distinct, 4)*5 + (8 if mode in {"Architecture Shifts", "Contrarian Insights"} else 0)),
                  "future_relevance": _normalize(48 + 6*min(official, 4) + min(seed["trend_score"], 70)/5 + (8 if horizon else 0)),
                  "business_impact_score": _normalize(importance + feedback - 8),
                  "architecture_impact_score": _normalize(importance - 6 + (6 if mode == "Architecture Shifts" else 0)),
                  "content_gap_score": gap,
                  "originality_score": _normalize(48 + gap/4 + (8 if mode == "Contrarian Insights" else 0))}
        impacts = {3: "teams may add the first explicit safeguards in pilot deployments",
                   6: "more pilots may need operational standards before they expand",
                   12: "larger rollouts may make ownership and repeatable controls procurement concerns",
                   24: "shared contracts or standards may emerge if adoption persists across organizations"}
        predicted = (f"If the observed signals carry through to adoption, {impacts[horizon]}." if horizon else
                     f"If {subject} gains adoption, {lens.name.lower()} requirements may change the rollout decision.")
        titles = {"Ignored Topics": f"The overlooked {lens.name.lower()} decisions behind {subject}",
                  "Future Trends": f"What {subject} could change in the next six months",
                  "Misconceptions": f"Testing the assumption that {lens.assumption[0].lower() + lens.assumption[1:]} in {subject}",
                  "Contrarian Insights": f"A case for a different {lens.name.lower()} approach to {subject}",
                  "Technology Radar": f"Adoption signals to watch for {subject}",
                  "Predictions": f"A {horizon}-month scenario for {lens.name.lower()} in {subject}",
                  "Architecture Shifts": f"Architecture decisions to revisit as {subject} evolves"}
        gap_note = f"{covered} of {sample_size} sampled editorial items covered {label.lower()}." if discussion is not None else "Coverage is unknown for this lens in the editorial sample."
        assumption_note = f"Assumption to test: {lens.assumption}. Compare against this approach: {lens.alternative}." if mode in {"Misconceptions", "Contrarian Insights"} else lens.alternative + "."
        evidence_note = f"Based on {len(based_on)} linked signals. {gap_note}" if based_on else f"Exploratory angle with no linked corroboration yet. {gap_note}"
        if horizon:
            evidence_note += f" Reassess if adoption does not broaden or a simpler alternative meets the same constraints. Watch: {lens.measure.lower()}."
        return {"id": identifier, "seed_id": seed["id"], "title": titles[mode][:235], "category": seed["category"], "domain": seed["domain"],
                "insight_type": mode, "framework": framework, **scores, "thought_leadership_score": thought_score(scores),
                "recommended_style": FRAMEWORKS[framework], "executive_summary": f"Investigate how {subject} affects {lens.name.lower()} decisions. {assumption_note}",
                "rationale": evidence_note, "predicted_impact": predicted, "business_relevance": lens.business, "architecture_relevance": lens.architecture,
                "second_order_impacts": {"Architecture": lens.architecture, "Governance": f"Decide who approves changes and owns measurement of {lens.measure.lower()}.",
                                         "Teams and skills": TEAM_IMPACTS[lens.name],
                                         "Validation": lens.measure + "."},
                "supporting_signals": based_on[:6], "gap": {"discussion_level": discussion, "importance_level": importance, "gap_score": gap if discussion is not None else None, "sample_size": sample_size},
                "trend_data": {"trend_score": seed["trend_score"], "radar": seed["radar"], "sources": distinct},
                "radar": "Established" if seed["radar"] == "Mature" else seed["radar"], "horizon_months": horizon,
                "confidence_score": min(88, _normalize(30 + 8*min(distinct, 5) + 5*min(official, 4) - lag)) if horizon and based_on else None,
                "generated_date": store.now().isoformat()}


def latest_seed_revision(tenant):
    with store.engine.connect() as connection:
        stamp = connection.execute(select(func.max(ideation_agent.ideas.c.discovered_at)).where(ideation_agent.ideas.c.tenant == tenant)).scalar_one()
    return stamp.replace(tzinfo=stamp.tzinfo or timezone.utc) if stamp else None


def start_batch(tenant, query="", revision=None):
    identifier = str(uuid5(NAMESPACE_URL, f"{tenant}:thought-snapshot:{revision.isoformat()}")) if revision else str(uuid4())
    try:
        with store.engine.begin() as connection:
            connection.execute(insert(batches).values(id=identifier, tenant=tenant, created_at=store.now(), status="queued", query=query))
    except IntegrityError:
        if revision is None:
            raise
        return identifier, False
    return identifier, True


def get_batch(tenant, identifier=None):
    statement = select(batches).where(batches.c.tenant == tenant)
    if identifier:
        statement = statement.where(batches.c.id == identifier)
    with store.engine.connect() as connection:
        row = connection.execute(statement.order_by(batches.c.created_at.desc()).limit(1)).mappings().first()
        return dict(row) if row else None


def _set_status(tenant, identifier, before, after, **fields):
    with store.engine.begin() as connection:
        return connection.execute(update(batches).where(batches.c.tenant == tenant, batches.c.id == identifier, batches.c.status == before)
                                  .values(status=after, **fields)).rowcount == 1


def dispatch_failed(tenant, identifier):
    _set_status(tenant, identifier, "queued", "failed", error="Thought Leadership queue unavailable. Try again.")


def recover_local():
    with store.engine.begin() as connection:
        connection.execute(update(batches).where(batches.c.status.in_(("queued", "running")))
                           .values(status="failed", error="The local worker restarted. Analyze again."))


def run_batch(tenant, identifier):
    if not _set_status(tenant, identifier, "queued", "running"):
        return
    try:
        batch = get_batch(tenant, identifier)
        cards = ThoughtLeadershipEngine().analyze(tenant, ideation_agent.list_cards(tenant), batch["query"])
        with store.engine.begin() as connection:
            for card in cards:
                statement = update(opportunities).where(opportunities.c.id == card["id"], opportunities.c.tenant == tenant).values(card=card)
                if not connection.execute(statement).rowcount:
                    try:
                        with connection.begin_nested():
                            connection.execute(insert(opportunities).values(id=card["id"], tenant=tenant, card=card))
                    except IntegrityError:
                        connection.execute(statement)
        _set_status(tenant, identifier, "running", "ready", result={"cards": cards})
        index_cards(tenant, cards)
    except Exception:
        logging.exception("Thought leadership run failed: %s", identifier)
        _set_status(tenant, identifier, "running", "failed", error="Thought Leadership analysis failed. Check the studio logs and try again.")


def get_card(tenant, identifier):
    with store.engine.connect() as connection:
        return connection.execute(select(opportunities.c.card).where(opportunities.c.tenant == tenant, opportunities.c.id == identifier)).scalar_one_or_none()


def index_cards(tenant, cards):
    if not vectors.URL or not cards:
        return
    try:
        activity = _activity(tenant)
        for start in range(0, len(cards), 16):
            pack = cards[start:start + 16]
            embeddings = vectors._embed([card["title"] + "\n" + card["rationale"] for card in pack])
            path = vectors._collection("thought_leadership", len(embeddings[0]))
            vectors._qdrant("PUT", path + "/points?wait=true", {"points": [
                {"id": card["id"], "vector": {"dense": embedding, "terms": vectors._sparse(card["title"])},
                 "payload": {"tenant": tenant, "topic": card["title"], "insight_type": card["insight_type"],
                             "score": card["thought_leadership_score"], "trend_data": card["trend_data"],
                             "rationale": card["rationale"], "generated_date": card["generated_date"],
                             "performance": activity[card["id"]]}}
                for card, embedding in zip(pack, embeddings, strict=True)]})
    except Exception:
        logging.exception("Could not update Thought Leadership Qdrant index")


def sync_card(tenant, identifier):
    if vectors.URL and (card := get_card(tenant, identifier)):
        index_cards(tenant, [card])
