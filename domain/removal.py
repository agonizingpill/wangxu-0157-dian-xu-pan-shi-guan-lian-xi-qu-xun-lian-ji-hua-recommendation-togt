"""动作练习路线拆线登记."""
import json

from runtime.errors import BusinessError

from domain import members, routes, zones


def get(conn, record_id):
    if type(record_id) is not str or not record_id:
        raise BusinessError("Missing record ID", 400, code="input")
    row = conn.execute(
        "SELECT * FROM removal_orders WHERE record_id=?",
        (record_id,),
    ).fetchone()
    if row is None:
        raise BusinessError("Unknown 拆线登记单", 404, code="not_found")
    return dict(row)


def _record_id(body):
    record_id = body.get("record_id")
    if type(record_id) is not str or not 1 <= len(record_id.strip()) <= 64:
        raise BusinessError("record_id must identify the source record", 400, code="input")
    return record_id.strip()


def _active_routes(conn):
    """当前可领的路线：路线 ready 且所在区位 open。"""
    rows = conn.execute(
        "SELECT r.*, z.status AS zone_status FROM routes r "
        "JOIN zones z ON z.record_id=r.zone_id"
    ).fetchall()
    return {row["record_id"]: dict(row) for row in rows
            if row["status"] == "ready" and row["zone_status"] == "open"}


def _roster(conn, body):
    """晚班名单：直接给 member_ids，或给当晚训练计划所在 day 推导。"""
    has_ids, has_day = "member_ids" in body, "day" in body
    if has_ids == has_day:
        raise BusinessError("Provide exactly one of member_ids or day", 400, code="input")
    if has_ids:
        member_ids = body["member_ids"]
        if type(member_ids) is not list or not member_ids or any(
            type(item) is not str or not item.strip() for item in member_ids
        ):
            raise BusinessError("member_ids must be a non-empty list of record IDs", 400, code="input")
        ids = [item.strip() for item in member_ids]
        if len(set(ids)) != len(ids):
            raise BusinessError("member_ids must not repeat a member", 400, code="input")
    else:
        day = body["day"]
        if type(day) is not int or day < 1:
            raise BusinessError("day must be a positive integer", 400, code="input")
        rows = conn.execute(
            "SELECT DISTINCT member_id FROM sessions WHERE day=? ORDER BY member_id", (day,),
        ).fetchall()
        ids = [row["member_id"] for row in rows]
        if not ids:
            raise BusinessError("No training plan roster exists for this day", 422, code="empty_roster")
    roster = [members.get(conn, member_id) for member_id in ids]
    return ids, roster


def _impact(conn, active, removed_id, roster):
    """模拟拆掉 removed_id 后，名单里每个人还有没有线、能不能练到目标动作。"""
    remaining = [route for route_id, route in active.items() if route_id != removed_id]
    stranded, off_move, kept = [], [], []
    for member in roster:
        in_window = [route for route in remaining
                     if member["min_grade"] <= route["grade"] <= member["max_grade"]]
        if not in_window:
            stranded.append(member["record_id"])
        elif any(route["move"] == member["preferred"] for route in in_window):
            kept.append(member["record_id"])
        else:
            off_move.append(member["record_id"])
    removed = active[removed_id]
    return {
        "route_id": removed_id,
        "color": removed["color"],
        "grade": removed["grade"],
        "move": removed["move"],
        "stranded_count": len(stranded),
        "off_move_count": len(off_move),
        "stranded_member_ids": sorted(stranded),
        "off_move_member_ids": sorted(off_move),
        "kept_member_ids": sorted(kept),
    }


def _rationale(recommended, other):
    return (
        f"荐拆{recommended['color']}线（{recommended['grade']}级{recommended['move']}，路线 "
        f"{recommended['route_id']}）：停练 {recommended['stranded_count']} 人、换动作 "
        f"{recommended['off_move_count']} 人；另一条 {other['color']}线会让 "
        f"{other['stranded_count']} 人停练、{other['off_move_count']} 人换动作。"
        "先比停练人数、再比换动作人数，取影响小者。"
    )


def _present(row):
    options = json.loads(row["analysis"])
    recommendation = next(
        option for option in options if option["route_id"] == row["recommended_route_id"]
    )
    return {
        "record_id": row["record_id"],
        "revision": row["revision"],
        "status": row["status"],
        "candidate_routes": json.loads(row["candidate_routes"]),
        "roster_size": row["roster_size"],
        "roster_member_ids": json.loads(row["roster"]),
        "options": options,
        "recommendation": {
            "route_id": row["recommended_route_id"],
            "rationale": recommendation["rationale"],
        },
        "removed_route_id": row["removed_route_id"],
        "removed_snapshot": json.loads(row["removed_snapshot"]) if row["removed_snapshot"] else None,
    }


def open_order(conn, body, role):
    record_id = _record_id(body)
    candidate = body.get("candidate_routes")
    if type(candidate) is not list or len(candidate) != 2 or any(
        type(item) is not str or not item.strip() for item in candidate
    ):
        raise BusinessError("candidate_routes must name two routes", 400, code="input")
    candidate_ids = sorted(item.strip() for item in candidate)
    if candidate_ids[0] == candidate_ids[1]:
        raise BusinessError("candidate_routes must name two different routes", 400, code="input")
    active = _active_routes(conn)
    for candidate_id in candidate_ids:
        routes.get(conn, candidate_id)
        if active.get(candidate_id) is None:
            raise BusinessError("Candidate route is not a currently available route", 422, code="route_state")
    roster_ids, roster = _roster(conn, body)

    previous = conn.execute(
        "SELECT * FROM removal_orders WHERE record_id=?", (record_id,),
    ).fetchone()
    if previous:
        same_request = (
            json.loads(previous["candidate_routes"]) == candidate_ids
            and json.loads(previous["roster"]) == roster_ids
        )
        if not same_request:
            raise BusinessError("Record ID already identifies different data", code="duplicate")
        return _present(dict(previous))

    options = [_impact(conn, active, candidate_id, roster) for candidate_id in candidate_ids]
    recommended = min(
        options,
        key=lambda option: (option["stranded_count"], option["off_move_count"], option["route_id"]),
    )
    other = next(option for option in options if option["route_id"] != recommended["route_id"])
    rationale = _rationale(recommended, other)
    for option in options:
        option["rationale"] = rationale if option["route_id"] == recommended["route_id"] else None

    conn.execute(
        'INSERT INTO removal_orders ("record_id", "status", "candidate_routes", "roster", '
        '"roster_size", "analysis", "recommended_route_id") VALUES (?, ?, ?, ?, ?, ?, ?)',
        (record_id, "opened", json.dumps(candidate_ids, ensure_ascii=False),
         json.dumps(roster_ids, ensure_ascii=False), len(roster_ids),
         json.dumps(options, ensure_ascii=False), recommended["route_id"]),
    )
    return _present(get(conn, record_id))


def confirm(conn, body, role):
    row = get(conn, body.get("record_id"))
    if row["revision"] != body.get("expected"):
        raise BusinessError("Removal order changed", code="stale")
    if row["status"] == "confirmed":
        return _present(row)
    route = routes.get(conn, row["recommended_route_id"])
    if route["status"] != "ready" or zones.get(conn, route["zone_id"])["status"] != "open":
        raise BusinessError("Recommended route is no longer available", 422, code="route_state")
    snapshot = {key: route[key] for key in ("record_id", "zone_id", "move", "grade", "color", "status")}
    conn.execute(
        "UPDATE routes SET status='removed', revision=revision+1 WHERE record_id=?",
        (route["record_id"],),
    )
    conn.execute(
        'UPDATE removal_orders SET status=\'confirmed\', revision=revision+1, '
        '"removed_route_id"=?, "removed_snapshot"=? WHERE record_id=?',
        (route["record_id"], json.dumps(snapshot, ensure_ascii=False), row["record_id"]),
    )
    return _present(get(conn, row["record_id"]))


def result(conn, body, role):
    return _present(get(conn, body.get("record_id")))


def list_records(conn, body, role):
    limit = body.get("limit", 25)
    after = body.get("after", "")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise BusinessError("limit must be an integer between 1 and 100", 400, code="input")
    if type(after) is not str or len(after) > 64:
        raise BusinessError("after must be a record ID", 400, code="input")
    if "status" in body and body["status"] not in ("opened", "confirmed"):
        raise BusinessError("status is outside its supported vocabulary", 400, code="input")
    if "status" in body:
        rows = conn.execute(
            'SELECT * FROM removal_orders WHERE "status"=? AND record_id>? ORDER BY record_id LIMIT ?',
            (body["status"], after, limit + 1),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM removal_orders WHERE record_id>? ORDER BY record_id LIMIT ?",
            (after, limit + 1),
        ).fetchall()
    items = [_present(dict(row)) for row in rows[:limit]]
    return {"items": items, "next": rows[limit - 1]["record_id"] if len(rows) > limit else None}
