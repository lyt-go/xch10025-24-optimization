# 野生动物追踪与研究系统

生态学家、野外考察队员和数据分析师共同追踪野生动物活动轨迹，记录行为观测数据，分析种群迁徙规律后按研究周期汇总报告。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/views/RecoveryWorkbench.vue   异常续办与回收交接专用工作台
│   ├── src/api/recovery.ts               回收续办工作台接口封装
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/recovery.py  异常补证、取件归属、收库签收接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/recovery_workbench.py 回收续办状态机与幂等规则
│   ├── app/recovery_seed.py     A/B、甲乙组和历史回收确定性场景
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          SQLite JSON 文档仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 物种登记 | `species_register` | 物种档案 | 物种名称、保护等级、分布区域 |
| 追踪设备 | `tracking_device` | 设备档案 | 设备编号、设备类型、佩戴对象 |
| 位置记录 | `location_record` | 位置数据 | 设备编号、经纬度、海拔高度 |
| 行为观测 | `behavior_observe` | 观测记录 | 观测对象、行为类型、起止时间 |
| 栖息地调查 | `habitat_survey` | 调查数据 | 调查区域、植被类型、水源距离 |
| 种群普查 | `population_census` | 普查记录 | 普查区域、目标物种、调查方法 |
| 迁徙路线 | `migration_track` | 迁徙路径 | 追踪个体、起点区域、途经区域 |
| 救护记录 | `rescue_record` | 救护档案 | 救护对象、发现地点、伤病情況 |
| 遗传样本 | `genetic_sample` | 样本档案 | 样本编号、来源个体、样本类型 |
| 巡护记录 | `patrol_record` | 巡护日志 | 巡护路线、巡护人员、发现情况 |
| 影像档案 | `photo_archive` | 影像记录 | 拍摄对象、拍摄地点、影像类型 |
| 研究成果 | `research_output` | 研究产出 | 成果标题、研究主题、作者团队 |
| 威胁评估 | `threat_assessment` | 评估报告 | 评估对象、威胁类别、威胁程度 |
| 装备管理 | `equipment_mgmt` | 装备档案 | 装备名称、装备类型、购入日期 |
| 公众宣教 | `public_education` | 宣教资料 | 资料名称、宣教主题、目标受众 |
| 合作项目 | `cooperation_project` | 项目档案 | 项目名称、合作机构、项目周期 |
| 数据分析 | `data_analysis` | 分析记录 | 分析主题、数据来源、分析方法 |
| 年度总结 | `annual_summary` | 总结报告 | 报告年份、覆盖物种、主要发现 |

## 异常续办与回收交接工作台

左侧导航进入「异常续办与回收交接」（路由 `/recovery-workbench`）。该工作台把网络中断后的补证续办、迟到异常并入原回收申请、甲乙组取件归属切换、终端收库提交和库岗唯一签收串成可审计回执链。

种子场景 `RC-20260523-CAM005` 已包含题述链路：

- 设备 `SAT-CAM-005` 的异常 A 有一份“服务端已落库、客户端响应丢失”的补证回执；
- 乙组从另一采集点补报迟到异常 B，B 显式加入原回收申请 `scope.added_position_ids`；
- 甲组持有当前有效取件回执 `PICK-CAM005-A-20260523-01`，乙组具备现场核验和接续资格；
- 另有未受理单 `RC-20260523-PAN002` 和已完成历史单 `RC-20260418-PAN007`，用于三栏分流及“日后位置不计入本次依据”的校验。

关键规则由 `app/services/recovery_workbench.py` 强制：

1. `reconcile` 找回 `response_delivery=lost` 的回执，并按持久化回执和位置记录核对真实结果。
2. 补证按 `idempotency_key` 和来源内容指纹去重；重复补交同一份来源只返回原回执，不生成第二份处置结果。
3. 每个异常位置必须有真实来源和值班员办理说明才能办结；来源缺失或仍为异常数据时阻断回收。
4. 工作台按 `未受理 / 已受理但未完成 / 已回收` 分流，并可从回收单跳回 `/location_record?设备编号=...&location_id=...`。
5. 取件裁决支持 `keep_a`（甲继续等候）和 `reassign_to_b`（甲先确认交回，旧回执置为 `returned`，乙在同一申请下确认新回执）。
6. 甲、乙终端均可提交收库；库岗签收只接受与 `pickup.current_receipt_id` 一致且 `status=valid` 的提交。旧组交回回执不能代替新组提交。
7. 签收是全单唯一动作；已签收后重复请求或响应丢失重入只返回原 `WH-IN-*` 签收回执，不要求另一组重复送交。
8. 签收前重新计算该设备全部未办结异常；范围外新发现的 C 点也会阻断。已完成单的 `scope.frozen_position_ids` 和 `basis_receipt_ids` 保持快照，后续发现位置只出现在 `later_discovered_positions`。

主要 API（前缀 `/api/recovery-workbench`）：

| 方法与路径 | 用途 |
| --- | --- |
| `GET /overview` | 三栏计数、单据摘要和完整进度 |
| `GET /cases` | 按 `bucket`、`device_code`、`keyword` 查询 |
| `GET /cases/{case_key}` | 回收单、回执时间线、阻断项和可签收状态 |
| `GET /devices/{device_code}/scope` | 从原设备回查所有回收申请及 A/B 范围 |
| `POST /cases/{key}/reconcile` | 网络恢复后核对中断回执与真实异常状态 |
| `POST /cases/{key}/late-anomalies` | 补报迟到异常并并入原申请 |
| `POST /cases/{key}/positions/{position_id}/evidence` | 提交补点来源（幂等键/来源指纹去重） |
| `POST /cases/{key}/positions/{position_id}/confirm` | 填写办理说明并办结异常、生成处置回执 |
| `POST /cases/{key}/pickup/decide` | 裁决甲组保留或交回后由乙组接续 |
| `POST /cases/{key}/pickup/return` | 甲组确认交回并使旧取件回执失效 |
| `POST /cases/{key}/pickup/confirm` | 当前组终端确认同一次取件持有人 |
| `POST /cases/{key}/warehouse/submissions` | 甲/乙终端分别提交收库 |
| `POST /cases/{key}/warehouse/sign` | 库岗核对当前回执并登记唯一实际入库 |

离线规则测试：

```bash
cd backend
.venv/bin/python -m unittest discover -s tests -v
```

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
