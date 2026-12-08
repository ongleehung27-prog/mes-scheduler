# Work-order-planning · 工序排程模拟器（集成 CT3 动态标准机时与每日开关机准备）

本项目导入了 **工序排程模拟器（Process Scheduling Simulator）**，并全面对接兄弟项目 `../CT3 Equipment Time` 输出的实时 SQLite 标准机时数据库（`ct3_planning_standard_time.sqlite`），将排程时间模型从“静态自定义经验时间”升级为 **近 7 个工作日实测动态设备机时 + 每日设备开关机准备时间** 双轨架构。

---

## 一、核心升级特性

1. **CT3 动态标准机时自动同步（`ct3_time_loader.py` + `manage.py`）**
   - 以只读 URI 模式（`?mode=ro`）直接读取 `../CT3 Equipment Time/output/ct3_planning_standard_time.sqlite`，不阻塞上游同步。
   - 实现 **三级兜底匹配**：`工单×工序 (work_order_process)` → `产品×工序 (product_process)` → `工序全局 (process_global)`，自动映射别名（如 `Guoxiao/ZJ ↔ R021-EVA / 210*105 mm`、`YangYing ↔ R022-静电喷涂PVK / 210*105 mm 玻璃`、`ALL-PVSK ↔ Z01-ALL-PVSK`）。
   - 每次 `manage.py once` / 60 秒后台采集自动刷新 `ct3_standard_times.json` 并嵌入 `mes_data.json`。也可单独运行 `python manage.py sync-ct3` 立即刷新。

2. **严格拆分两类设备时间（绝不重复计入）**
   - **Metric 1（单次工艺标准机时）**：`std_total_per_run_min = std_process_min（纯工艺加工） + std_per_run_prep_min（单次上下料/抽真空/换片准备）`。
   - **Metric 2（每日设备开关机准备时间）**：按活跃开机工作日计入设备开机准备与关机降温：
     - **E6 蒸镀（`EQ-0012` / `蒸发`）**：每日开机升温 `134.9 min` + 关机降温 `95.7 min` = **`230.6 min/天`**
     - **E5 PVD（`EQ-0013` / `PVD`）**：每日开机抽真空/烧靶准备 **`56.9 min/天`**
     - 其余设备（E20 ALD、E13/E23 激光、E64/E65 喷涂、E16 层压等）：单次准备已计入 Metric 1，日开关机为 `0 min`。

3. **页面双模式实时切换 & 内置对比分析（`index.html`）**
   - 顶部工具栏一键切换：`⚡ CT3 动态标准机时` / `📝 原有自定义时间` / `📊 旧版 MES 扫码中位数`，并支持独立开关 `🔌 计入设备每日开关机准备时间`。
   - **Page 1（排程与早会看板）**：早会安排表与甘特图直观呈现每日 ⚡ 开机准备 / ❄ 关机降温时段；KPI 新增工艺总机时与每日开关机准备耗时；工艺路线表标注每步时间来源（`CT3工单`/`CT3产品`/`CT3全局`/`原自定义`）与 `纯工艺+炉次准备` 拆分。
   - **Page 2（Dashboard & Part 4 Graph Flow）**：自动将早班开机升温/准备与晚班关机降温插入对应机台时间轴，自动顺延后续排产与跨工序工单依赖；区分 `E64 超声波喷涂` 与 `E65 静电喷涂`。
   - **⚖ 排班差异对比弹窗**：页面内一键对当前在制工单执行双模式仿真，展示 Makespan、设备总机时、各批次完工时间与单工序耗时差异。

---

## 二、快速使用

```powershell
# 1. 仅刷新 CT3 动态标准机时（读取 ../CT3 Equipment Time/output/ct3_planning_standard_time.sqlite）
python manage.py sync-ct3

# 2. 执行一次完整 MES + CT3 同步
python manage.py once

# 3. 启动本地看板（或双击 start_dashboard.bat）
python manage.py start-web

# 4. 运行自动化排班差异对比脚本（输出 comparison_result.json）
python compare_schedules.py
```

配置文件说明：复制 `config.example.json` 为 `config.json`（已加入 `.gitignore`），可自定义 `CT3_DB_PATH`（默认自动指向 `../CT3 Equipment Time/output/ct3_planning_standard_time.sqlite`）。
