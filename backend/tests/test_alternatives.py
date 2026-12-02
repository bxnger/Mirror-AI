"""What-If alternatives mode, structured risk params, goal archiving (backward compatible)."""
import pytest

from app.services.whatif import compare, scenario_metrics

PATHS = [
    {"id": 1, "title": "Path A: college", "priority": 5, "status": "open", "weeks_left": 20},
    {"id": 2, "title": "Path B: 10th grade", "priority": 5, "status": "open", "weeks_left": 20},
]


def codes(m):
    return [r["code"] for r in m["risks"]]


def test_allocation_mode_unchanged_flags_other_path():
    a = scenario_metrics({"id": 10, "name": "A", "allocations": {1: 6}}, PATHS, 12)
    assert a["mode"] == "allocation"
    assert "unfunded_goal" in codes(a) and "concentration" in codes(a)
    assert a["priority_alignment"] is not None


def test_alternatives_mode_judges_each_option_on_its_own_goals():
    a = scenario_metrics({"id": 10, "name": "A", "allocations": {1: 6}}, PATHS, 12, mode="alternatives")
    assert a["mode"] == "alternatives"
    assert "unfunded_goal" not in codes(a) and "concentration" not in codes(a)
    assert a["priority_alignment"] is None
    assert [r["goal_id"] for r in a["allocations"]] == [1]
    assert a["total_hours"] == 6 and a["slack_hours"] == 6


def test_alternatives_mode_keeps_real_risks():
    zero = scenario_metrics({"id": 11, "name": "B", "allocations": {2: 0}}, PATHS, 12, mode="alternatives")
    risk = next(r for r in zero["risks"] if r["code"] == "unfunded_goal")
    assert risk["goal_id"] == 2 and risk["params"] == {"goal_title": "Path B: 10th grade"}
    over = scenario_metrics({"id": 12, "name": "C", "allocations": {1: 15}}, PATHS, 12, mode="alternatives")
    assert "over_capacity" in codes(over)
    thin = scenario_metrics({"id": 13, "name": "D", "allocations": {1: 1}}, PATHS, 12, mode="alternatives")
    assert "thin_allocation" in codes(thin)
    obs = scenario_metrics({"id": 14, "name": "E", "allocations": {1: 6}}, PATHS, 12,
                           {"weekly_actual_hours_avg": 3, "per_goal": {1: {"avg_actual_hours": 2}}}, mode="alternatives")
    assert {"above_observed_capacity", "above_observed_goal_pace"} <= set(codes(obs))


def test_every_risk_has_params():
    m = scenario_metrics({"id": 1, "name": "X", "allocations": {1: 11, 2: 1}}, PATHS, 12,
                         {"weekly_actual_hours_avg": 3, "per_goal": {1: {"avg_actual_hours": 2}}})
    m2 = scenario_metrics({"id": 2, "name": "Y", "allocations": {1: 15}}, PATHS, 12)
    m3 = scenario_metrics({"id": 3, "name": "Z", "allocations": {1: 6, 2: 6}}, PATHS, 12)
    risks = m["risks"] + m2["risks"] + m3["risks"]
    assert {"thin_allocation", "above_observed_goal_pace", "above_observed_capacity", "concentration",
            "over_capacity", "unfunded_goal", "no_slack"} <= {r["code"] for r in risks}
    assert all(isinstance(r["params"], dict) for r in risks)
    conc = next(r for r in risks if r["code"] == "concentration")
    assert conc["params"] == {"goal_title": "Path A: college", "share_percent": 92}


def test_compare_alternatives_has_no_cross_goal_deltas():
    a = scenario_metrics({"id": 10, "name": "A", "allocations": {1: 6}}, PATHS, 12, mode="alternatives")
    b = scenario_metrics({"id": 11, "name": "B", "allocations": {2: 8}}, PATHS, 12, mode="alternatives")
    c = compare([a, b])
    assert c["mode"] == "alternatives" and c["diffs"][0]["goals"] == [] and c["diffs"][0]["total_hours_delta"] == 2
    assert c["best_priority_alignment_scenario_id"] is None
    assert "альтернатив" in c["notes"][0]


def test_unknown_mode_rejected():
    with pytest.raises(ValueError):
        scenario_metrics({"id": 1, "name": "A", "allocations": {1: 1}}, PATHS, 12, mode="paths")


# --------------------------------------------------------------------------- API

PASSWORD = "correct horse 42"


@pytest.fixture()
def ctx(client):
    d = client.post("/api/auth/register", json={"email": "alt@example.com", "password": PASSWORD}).json()
    uid, h = d["account"]["user_id"], {"Authorization": f"Bearer {d['tokens']['access_token']}"}
    client.put(f"/api/users/{uid}/current-self", headers=h, json={"weekly_hours_available": 12})
    goals = []
    for title in ("Path A: college", "Path B: 10th grade"):
        goals.append(client.post(f"/api/users/{uid}/goals", headers=h, json={
            "title": title, "domain": "path", "metric_type": "milestones",
            "target": {"priority": 5, "milestones": [{"title": "step 1"}, {"title": "step 2"}]},
        }).json()["id"])
    scs = [client.post(f"/api/users/{uid}/scenarios", headers=h,
                       json={"name": n, "allocations": [{"goal_id": g, "hours_per_week": hrs}]}).json()["id"]
           for n, g, hrs in (("A", goals[0], 6), ("B", goals[1], 8))]
    return {"c": client, "uid": uid, "h": h, "goals": goals, "scs": scs}


def compare_api(ctx, **extra):
    r = ctx["c"].post(f"/api/users/{ctx['uid']}/whatif/compare", headers=ctx["h"],
                      json={"scenario_ids": ctx["scs"], **extra})
    assert r.status_code == 201, r.text
    return r.json()


def test_api_default_is_backward_compatible(ctx):
    comp = compare_api(ctx)
    assert comp["metrics"]["mode"] == "allocation"
    assert "unfunded_goal" in [r["code"] for r in comp["metrics"]["scenarios"][0]["risks"]]


def test_api_alternatives_mode(ctx):
    comp = compare_api(ctx, mode="alternatives")
    assert comp["metrics"]["mode"] == "alternatives" and comp["metrics"]["comparison"]["mode"] == "alternatives"
    for sc in comp["metrics"]["scenarios"]:
        assert sc["mode"] == "alternatives"
        assert not {"unfunded_goal", "concentration"} & {r["code"] for r in sc["risks"]}
        assert len(sc["allocations"]) == 1
    assert "взаимоисключающие" in comp["explanation"]["priority_fit"]
    assert ctx["c"].post(f"/api/users/{ctx['uid']}/whatif/compare", headers=ctx["h"],
                         json={"scenario_ids": ctx["scs"], "mode": "paths"}).status_code == 422


def test_goal_archive_and_restore(ctx):
    c, uid, h, (ga, gb) = ctx["c"], ctx["uid"], ctx["h"], ctx["goals"]
    r = c.patch(f"/api/users/{uid}/goals/{gb}", headers=h, json={"status": "archived"})
    assert r.status_code == 200 and r.json()["status"] == "archived"
    twin = c.get(f"/api/users/{uid}/twin", headers=h).json()
    assert [s["goal_id"] for s in twin["current_self"]["skills"]] == [ga]
    assert [g["goal_id"] for g in c.get(f"/api/users/{uid}/gap", headers=h).json()["goals"]] == [ga]
    assert c.post(f"/api/users/{uid}/scenarios", headers=h,
                  json={"name": "X", "allocations": [{"goal_id": gb, "hours_per_week": 2}]}).status_code == 422
    # allocation-mode comparison no longer reports the archived path as unfunded
    comp = compare_api(ctx)
    a = next(s for s in comp["metrics"]["scenarios"] if s["scenario_id"] == ctx["scs"][0])
    assert "unfunded_goal" not in [r["code"] for r in a["risks"]]
    events = c.get(f"/api/users/{uid}/memory", headers=h).json()["events"]
    assert any(e["event_type"] == "goal_changed" and e["payload"].get("action") == "archived" for e in events)
    assert c.patch(f"/api/users/{uid}/goals/{gb}", headers=h, json={"status": "active"}).json()["status"] == "active"
    assert len(c.get(f"/api/users/{uid}/twin", headers=h).json()["current_self"]["skills"]) == 2
    assert c.patch(f"/api/users/{uid}/goals/{gb}", headers=h, json={"status": "deleted"}).status_code == 422


def test_goal_archive_is_private(ctx):
    d = ctx["c"].post("/api/auth/register", json={"email": "x@example.com", "password": PASSWORD}).json()
    other = {"Authorization": f"Bearer {d['tokens']['access_token']}"}
    url = f"/api/users/{ctx['uid']}/goals/{ctx['goals'][0]}"
    assert ctx["c"].patch(url, json={"status": "archived"}).status_code == 401
    assert ctx["c"].patch(url, headers=other, json={"status": "archived"}).status_code == 404
