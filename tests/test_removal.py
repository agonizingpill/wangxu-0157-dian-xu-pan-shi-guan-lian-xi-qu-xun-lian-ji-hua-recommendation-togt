"""晚班 28 人、二级蓝线/三级绿线/三级橙线的拆线登记验收。"""
import threading
import time

from runtime.dispatch import invoke
from runtime.errors import BusinessError
from tests.support import ServiceCase, contains

DAY = 20
ROUTES = {"blue": "nb", "green": "ng", "orange": "no"}


def build_night(database):
    """开放两个区位并挂三条当晚路线，登记 28 名平衡目标的晚班训练者。

    2 人只练二级、10 人只练三级、16 人两级都练；训练目标均为 balance。
    种子自带的 r1-r3 不是当晚开放路线，先拆除以免进入影响测算。
    """
    for route_id in ("r1", "r2", "r3"):
        invoke("remove-route", {"record_id": route_id, "expected": 1}, "operator", database)
    invoke("open-zone", {"record_id": "nz1", "name": "晚班A墙", "area": "slab",
                         "capacity": 20, "status": "open"}, "admin", database)
    invoke("open-zone", {"record_id": "nz2", "name": "晚班B墙", "area": "vertical",
                         "capacity": 20, "status": "open"}, "admin", database)
    invoke("set-route", {"record_id": ROUTES["blue"], "zone_id": "nz1", "move": "balance",
                         "grade": 2, "color": "blue", "status": "ready"}, "operator", database)
    invoke("set-route", {"record_id": ROUTES["green"], "zone_id": "nz1", "move": "balance",
                         "grade": 3, "color": "green", "status": "ready"}, "operator", database)
    invoke("set-route", {"record_id": ROUTES["orange"], "zone_id": "nz2", "move": "footwork",
                         "grade": 3, "color": "orange", "status": "ready"}, "operator", database)
    windows = [(2, 2)] * 2 + [(3, 3)] * 10 + [(2, 3)] * 16
    member_ids = []
    for index, (low, high) in enumerate(windows, start=1):
        member_id = f"nm{index:02d}"
        invoke("enroll", {"record_id": member_id, "nickname": f"晚班{index:02d}",
                          "min_grade": low, "max_grade": high,
                          "preferred": "balance"}, "operator", database)
        invoke("request-plan", {"record_id": f"ns{index:02d}", "member_id": member_id,
                                "day": DAY, "limit_count": 3,
                                "rotation": "varied"}, "operator", database)
        member_ids.append(member_id)
    return member_ids


def open_order(database, record_id="no1", **extra):
    body = {"record_id": record_id, "candidate_routes": [ROUTES["blue"], ROUTES["green"]],
            "day": DAY}
    body.update(extra)
    return invoke("open-removal-order", body, "operator", database)


class RemovalOrderTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.member_ids = build_night(self.database)

    def option(self, order, route_id):
        return next(option for option in order["options"] if option["route_id"] == route_id)

    def test_order_counts_both_removal_impacts(self):
        order = open_order(self.database)
        blue = self.option(order, ROUTES["blue"])
        green = self.option(order, ROUTES["green"])
        contains(self, blue, {"route_id": "nb", "color": "blue", "grade": 2, "move": "balance",
                              "stranded_count": 2, "off_move_count": 0})
        contains(self, green, {"route_id": "ng", "color": "green", "grade": 3, "move": "balance",
                               "stranded_count": 0, "off_move_count": 10})
        self.assertEqual(len(blue["stranded_member_ids"]), 2)
        self.assertEqual(blue["kept_member_ids"], self.member_ids[2:])
        self.assertEqual(len(green["off_move_member_ids"]), 10)
        self.assertEqual(len(green["kept_member_ids"]), 18)
        contains(self, order, {"status": "opened", "roster_size": 28,
                               "recommendation": {"route_id": ROUTES["green"]}})
        self.assertIn("荐拆green", order["recommendation"]["rationale"])

    def test_three_of_five_orders_finish_within_65ms(self):
        elapsed = []
        for index in range(5):
            started = time.perf_counter()
            open_order(self.database, record_id=f"fast{index}")
            elapsed.append((time.perf_counter() - started) * 1000)
        self.assertGreaterEqual(sum(duration <= 65 for duration in elapsed), 3, elapsed)

    def test_three_routes_still_available_when_order_opens(self):
        open_order(self.database)
        current = {route["record_id"]: route for route in
                   invoke("current-routes", {}, "viewer", self.database)["routes"]}
        for route_id in ROUTES.values():
            contains(self, current[route_id], {"status": "ready"})

    def test_confirm_removes_only_recommended_route_once(self):
        order = open_order(self.database)
        confirmed = invoke("confirm-removal-order", {"record_id": order["record_id"],
                                                     "expected": 1}, "operator", self.database)
        contains(self, confirmed, {"status": "confirmed", "revision": 2,
                                   "removed_route_id": ROUTES["green"]})
        current = {route["record_id"]: route for route in
                   invoke("current-routes", {}, "viewer", self.database)["routes"]}
        self.assertNotIn(ROUTES["green"], current)
        contains(self, current[ROUTES["blue"]], {"status": "ready"})
        contains(self, current[ROUTES["orange"]], {"status": "ready"})
        # 旧单重试不重复拆线，版本与结果保持不变。
        replayed = invoke("confirm-removal-order", {"record_id": order["record_id"],
                                                     "expected": 2}, "operator", self.database)
        contains(self, replayed, {"status": "confirmed", "revision": 2,
                                  "removed_route_id": ROUTES["green"]})
        green = invoke("list-routes", {"limit": 100}, "viewer", self.database)
        self.assertEqual(next(item for item in green["items"] if item["record_id"] == ROUTES["green"])["revision"], 2)

    def test_concurrent_confirmations_remove_one_route(self):
        order = open_order(self.database, record_id="race1")
        outcomes, errors = [], []

        def worker():
            try:
                outcomes.append(invoke("confirm-removal-order",
                                       {"record_id": "race1", "expected": 1},
                                       "operator", self.database))
            except BusinessError as error:
                errors.append(error.code)

        barrier = threading.Barrier(2)

        def synchronized_worker():
            barrier.wait()
            worker()

        threads = [threading.Thread(target=synchronized_worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        # 一个事务先确认并推进版次，另一个拿到 stale；没有任何一路重复拆线。
        self.assertEqual(len(outcomes), 1, errors)
        self.assertEqual(errors, ["stale"])
        self.assertEqual(outcomes[0]["status"], "confirmed")
        self.assertEqual(outcomes[0]["removed_route_id"], ROUTES["green"])
        stored = invoke("get-removal-order", {"record_id": "race1"}, "viewer", self.database)
        contains(self, stored, {"status": "confirmed", "removed_route_id": ROUTES["green"]})
        # 落败的定线员按新版重试，得到同一份确认结果而不再拆线。
        retried = invoke("confirm-removal-order", {"record_id": "race1", "expected": 2},
                         "operator", self.database)
        contains(self, retried, {"status": "confirmed", "revision": 2,
                                 "removed_route_id": ROUTES["green"]})
        green = invoke("list-routes", {"limit": 100}, "viewer", self.database)
        self.assertEqual(next(item for item in green["items"] if item["record_id"] == ROUTES["green"])["revision"], 2)

    def test_same_idempotency_key_replays_single_confirmation(self):
        order = open_order(self.database, record_id="idem1")
        body = {"record_id": "idem1", "expected": 1}
        first = invoke("confirm-removal-order", body, "operator", self.database, request_key="key-1")
        second = invoke("confirm-removal-order", body, "operator", self.database, request_key="key-1")
        self.assertEqual(first, second)
        green = invoke("list-routes", {"limit": 100}, "viewer", self.database)
        self.assertEqual(next(item for item in green["items"] if item["record_id"] == ROUTES["green"])["revision"], 2)

    def test_rebuilt_same_color_route_is_not_removed_by_old_order_retry(self):
        order = open_order(self.database, record_id="rebuild1")
        invoke("confirm-removal-order", {"record_id": "rebuild1", "expected": 1},
               "operator", self.database)
        # 原墙挂回同色新线（不同 record_id，另一区位避免同区同色冲突）。
        invoke("set-route", {"record_id": "ng2", "zone_id": "nz2", "move": "balance",
                             "grade": 3, "color": "green", "status": "ready"}, "operator", self.database)
        replayed = invoke("confirm-removal-order", {"record_id": "rebuild1", "expected": 2},
                          "operator", self.database)
        contains(self, replayed, {"status": "confirmed", "removed_route_id": ROUTES["green"]})
        current = {route["record_id"]: route for route in
                   invoke("current-routes", {}, "viewer", self.database)["routes"]}
        contains(self, current["ng2"], {"status": "ready", "color": "green"})

    def test_order_lookup_identifies_removed_original_route(self):
        order = open_order(self.database, record_id="lookup1")
        invoke("confirm-removal-order", {"record_id": "lookup1", "expected": 1},
               "operator", self.database)
        result = invoke("get-removal-order", {"record_id": "lookup1"}, "viewer", self.database)
        contains(self, result, {"removed_route_id": ROUTES["green"],
                                "removed_snapshot": {"record_id": ROUTES["green"], "color": "green",
                                                     "grade": 3, "move": "balance", "status": "ready"}})

    def test_explicit_member_ids_match_day_roster(self):
        order = invoke("open-removal-order",
                       {"record_id": "explicit1",
                        "candidate_routes": [ROUTES["blue"], ROUTES["green"]],
                        "member_ids": self.member_ids}, "operator", self.database)
        self.assertEqual(order["roster_member_ids"], self.member_ids)
        self.assertEqual(self.option(order, ROUTES["blue"])["stranded_count"], 2)

    def test_writer_role_required(self):
        with self.assertRaises(BusinessError) as rejected:
            invoke("open-removal-order",
                   {"record_id": "denied", "candidate_routes": ["nb", "ng"], "day": DAY},
                   "viewer", self.database)
        self.assertEqual(rejected.exception.status, 403)
        with self.assertRaises(BusinessError) as rejected:
            invoke("confirm-removal-order", {"record_id": "no1", "expected": 1},
                   "viewer", self.database)
        self.assertEqual(rejected.exception.status, 403)

    def test_candidate_must_be_available_route(self):
        invoke("remove-route", {"record_id": ROUTES["orange"], "expected": 1},
               "operator", self.database)
        with self.assertRaises(BusinessError) as rejected:
            invoke("open-removal-order",
                   {"record_id": "bad1", "candidate_routes": [ROUTES["blue"], ROUTES["orange"]],
                    "day": DAY}, "operator", self.database)
        self.assertEqual(rejected.exception.status, 422)
        self.assertEqual(rejected.exception.code, "route_state")

    def test_unknown_day_roster_rejected(self):
        with self.assertRaises(BusinessError) as rejected:
            invoke("open-removal-order",
                   {"record_id": "bad2", "candidate_routes": ["nb", "ng"], "day": 999},
                   "operator", self.database)
        self.assertEqual(rejected.exception.status, 422)
        self.assertEqual(rejected.exception.code, "empty_roster")

    def test_order_id_replay_is_idempotent(self):
        first = open_order(self.database, record_id="dup1")
        second = open_order(self.database, record_id="dup1")
        self.assertEqual(first, second)
        with self.assertRaises(BusinessError) as rejected:
            invoke("open-removal-order",
                   {"record_id": "dup1",
                    "candidate_routes": [ROUTES["blue"], ROUTES["orange"]],
                    "day": DAY}, "operator", self.database)
        self.assertEqual(rejected.exception.code, "duplicate")

    def test_list_orders_filters_status(self):
        open_order(self.database, record_id="list1")
        open_order(self.database, record_id="list2")
        invoke("confirm-removal-order", {"record_id": "list1", "expected": 1},
               "operator", self.database)
        confirmed = invoke("list-removal-orders", {"status": "confirmed"}, "viewer", self.database)
        self.assertEqual([item["record_id"] for item in confirmed["items"]], ["list1"])
        opened = invoke("list-removal-orders", {"status": "opened"}, "viewer", self.database)
        self.assertEqual([item["record_id"] for item in opened["items"]], ["list2"])
        self.assertEqual(confirmed["items"][0]["removed_route_id"], ROUTES["green"])
