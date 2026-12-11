# 垫序 · 攀石馆练习区训练计划推荐

攀石馆教练用开放练习区和已完成动作生成训练候选表。习练者登记自己希望复习的难度窗与动作类型，教练记录每次完成；研究计划不替代场馆的现场检查。

## 启动

```sh
python3 -m app demo
python3 -m unittest -q
docker compose up --build --wait
```

API 默认监听 `127.0.0.1:19916`。本地 CLI 操作通过 `python3 -m app commands --role operator` 查看。
服务端使用 Python 3.11.2 标准库。SQLite 持久化、HTTP 调用、权限及备份流程见 [运行文档](docs/operating.md)。
演示账号及登录方式见 [角色说明](docs/roles.md)。

## 业务记录

- **练习区开放登记**。区位名唯一，临时关闭即从在线练习区域移除。写入 `open-zone`，查询 `list-zones`，操作 `set-zone-status`, `active-zones`。
- **动作练习路线**。路线由区位颜色识别，关闭区与拆除路线不进入搜索。写入 `set-route`，查询 `list-routes`，操作 `current-routes`, `remove-route`。
- **训练者难度目标**。难度目标可调整，超过目标窗的路线不参与候选。写入 `enroll`，查询 `list-members`，操作 `revise-goals`, `matches-goals`。
- **练习完成回执**。以训练者路线日期去重，只读取过去七日已完成动作。写入 `log-practice`，查询 `list-practice`，操作 `recent-completed`。
- **练习轮换计划**。按近期完成动作计数逐次重排，支持偏好优先或动作覆盖优先。写入 `request-plan`，查询 `list-session`，操作 `recommend-practice`。
- **动作练习路线拆线登记**。开单时模拟拆掉任一候选线对当晚名单的影响，逐线给出没线练与有线但练不到目标动作的人数并荐拆一条；确认只拆荐拆线并留存原线快照。写入 `open-removal-order`、`confirm-removal-order`，查询 `get-removal-order`、`list-removal-orders`。

## CLI 示例

```sh
python3 -m app seed
python3 -m app call recommend-practice --role viewer --body '{"record_id": "s1"}'
python3 -m app call set-zone-status --role admin --body '{"record_id": "z1", "expected": 1, "status": "closed"}'
python3 -m app call recommend-practice --role viewer --body '{"record_id": "s1"}'
```

拆线登记需要当晚两条候选线仍可领，名单用 `member_ids` 直接给或用 `day` 从当晚训练计划推导：

```sh
python3 -m app call open-removal-order --role operator --body '{"record_id": "o1", "candidate_routes": ["nb", "ng"], "day": 20}'
python3 -m app call confirm-removal-order --role operator --body '{"record_id": "o1", "expected": 1}'
python3 -m app call get-removal-order --role viewer --body '{"record_id": "o1"}'
```

确认命令带 `Idempotency-Key` 或用同一单号重试都不会重复拆线；原墙挂回同色新线后，旧单重试只返回既有结果，新线照常可领。

示例记录和验证命令在 `fixtures/`、`tests/`。授权边界和动作返回的记录版次均可从 HTTP 响应核查。
