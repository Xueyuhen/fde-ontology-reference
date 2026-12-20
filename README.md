# FDE Ontology Reference Architecture

> 一个可本地运行、零第三方依赖的 **Palantir Foundry 风格本体（Ontology）参考工程**，覆盖 FDE（Forward Deployed Engineer）交付企业级本体解决方案所需的典型能力：多源集成、语义建模、派生属性、共享 Object Set、业务审批（SoD）、模型变更审批、全链路血缘、RBAC 审计与 Agent 工具接入。
>
> A local-first, zero-dependency **Palantir Foundry-style Ontology reference implementation** for Forward Deployed Engineers—covering data integration, semantic modeling, derived properties, shared object sets, approval workflows (SoD), ontology schema proposals, end-to-end lineage, RBAC audit diffs, and a tool-governed Agent layer.

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
![Dependencies](https://img.shields.io/badge/Dependencies-Zero-success)
![License](https://img.shields.io/badge/License-MIT-blue)
![LLM](https://img.shields.io/badge/Agent-OpenAI_Compatible_%2F_Offline-purple)

**语言 / Language：** [中文](#中文说明) · [English](#english)

> 📖 **零基础入门教程 / Beginner's Guide**：第一次接触本体或 Palantir Foundry？请直接阅读 **[《零基础读懂 FDE 本体工程：从全景架构到一步步实操》](docs/BEGINNER_GUIDE.md)**（含 SVG 全景架构图、6 张 Mermaid 流程图与逐按钮操作指南）。

---

## 中文说明

### 1. 原版来源与致谢（重要标注）

本工程的**业务案例、订单数据模型与四部曲学习路径**源自 **Emmanuel Oyekanlu（GitHub: [@manuelbomi](https://github.com/manuelbomi)）** 开源的 Palantir Foundry 端到端图文教程系列（MIT License）：

| 部分 | 上游原版仓库 | 原版内容 | 本工程的实现方式 |
|---|---|---|---|
| Part 1 | [palantir-foundry-data-pipelines](https://github.com/manuelbomi/palantir-foundry-data-pipelines) | Pipeline Builder 图文教程 + 3 个示例订单/客户 CSV | 用 Python 标准库实现可执行的清洗、Join、Union 管道，并复用其 3 个原始 CSV |
| Part 2 | [palantir-foundry-ontology](https://github.com/manuelbomi/palantir-foundry-ontology) | Ontology Manager 注册 `Order` 对象（主键/Title/属性映射） | 实现元数据驱动的对象索引、派生属性与双向关系遍历 |
| Part 3 | [palantir-foundry-workshop-apps](https://github.com/manuelbomi/palantir-foundry-workshop-apps) | Workshop 低代码搭建履约仪表盘（47 张截图） | 用原生前端 + SVG 还原“单一筛选 Object Set 驱动表格与图表”模式 |
| Part 4 | [palantir-foundry-fde-playbook](https://github.com/manuelbomi/palantir-foundry-fde-playbook) | FDE 收官方法论 + Reassign / Close Actions 设计描述 | 将 Actions 落地为可执行代码，并补齐审批、血缘、模型提案与 Agent 接入 |

**本仓库在原版基础上的扩展（原创部分）：**
- 原版为图文教程，仅含 CSV 与截图，无法在本地运行；本仓库将其落地为**一键启动、零依赖的可运行系统**。
- 新增 `Employee`、`Facility`、`ApprovalRequest` 对象与 4 类 Link Types，新增 `total_amount`、`risk_level` 派生属性与 3 个共享 Object Sets。
- 新增**高价值订单关闭审批流（含职责分离 SoD 与前后值审计）**、**本体模型变更提案审批（模拟 Ontology Branch）**、**三级血缘图谱**。
- 新增 **Agent 工具层（8 个受治理工具 + Manifest + Trace）**，支持 OpenAI 兼容接口（如 SiliconFlow DeepSeek）与离线规划器。
- 本仓库为独立学习与参考项目，**与 Palantir Technologies 无隶属或背书关系**。

### 2. 为什么这是典型的 FDE 本体解决方案？

企业数字化最常见的困境不是“没有数据”，而是：**并购或系统拆分后，多套系统口径不一；报表、业务系统和 AI 各自解释业务，数字对不上、操作不可控、出了问题查不清来源。**

本体（Ontology）在原始数据与业务应用/AI 之间建立统一的业务语义层：
- **上游（集成）**：清洗并统一异构数据源，保留血缘。
- **核心（语义）**：把“表中的行”定义为业务对象（Object），明确身份（主键）、显示名（Title）、属性、派生规则与对象关系（Link）。
- **下游（消费与写回）**：应用、审批流和 Agent 共享同一套对象定义；所有写回必须经过受权限与业务规则（Guardrails）约束的 Action，并留下审计与前后值。

### 3. 总体架构

```mermaid
flowchart LR
    subgraph Sources["1. 数据源 Systems of Record"]
        A1[公司 A 订单 CSV]
        A2[公司 B 订单 CSV]
        A3[统一客户主表]
        A4[员工 / 履约中心主数据]
    end

    subgraph Pipeline["2. 数据管道 pipeline.py"]
        B1[Clean & Standardize]
        B2[Join Customer Crosswalk]
        B3[Union & Route Facility]
        B4[(all_orders 等 4 个数据集)]
    end

    subgraph Ontology["3. 本体层 ontology.py (v1+)"]
        C1[Object Types × 5<br/>Order / Customer / Employee<br/>Facility / ApprovalRequest]
        C2[Derived: total_amount / risk_level]
        C3[Link Types × 4]
        C4[Shared Object Sets × 3]
        C5[Schema Proposals 模型变更审批]
    end

    subgraph Governance["4. 治理与消费"]
        D1[Workshop 仪表盘]
        D2[Approval Queue 业务审批 / SoD]
        D3[Lineage 血缘图谱]
        D4[Audit Log 前后值审计]
    end

    subgraph Agent["5. 智能体接入 agent.py"]
        E1[Tool Manifest × 8]
        E2[LLM Function Calling / 离线兜底]
    end

    Sources --> Pipeline --> Ontology
    Ontology --> D1 & D2 & D3
    Ontology --> E1 --> E2
    D2 -. 写回受治理 .-> C1
    E2 -. 仅能调用工具 .-> Ontology
```

### 4. 本体典型能力覆盖矩阵

| 本体核心概念 | 对应 Foundry 能力 | 本工程实现 | FDE 设计取舍 |
|---|---|---|---|
| **Object Types（对象类型）** | Ontology Manager | 5 类：`Order`、`Customer`、`Employee`、`Facility`、`ApprovalRequest`（本体原生对象） | 先找业务名词，而非照搬表结构 |
| **Properties & Identity（属性与身份）** | Primary Key / Title Property | `Order` 主键 `order_id`、Title `item_name`；属性带类型与业务标签 | 主键必须符合粒度；Title 要让人类读得懂 |
| **Derived Properties（派生属性）** | Derived / Computed Properties | `total_amount = quantity × unit_price`；`risk_level`（按关闭状态与到期天数分档） | 计算逻辑收敛在语义层，避免各端重复实现 |
| **Link Types（关系类型）** | Link Types / Foreign Keys | 4 类：`CustomerOrders`、`EmployeeAssignedOrders`、`FacilityOrders`、`OrderApprovalRequests` | 显式声明两侧键、方向与基数，禁止靠名称猜 JOIN |
| **Object Sets（对象集合）** | Object Set Variables / Saved Sets | 派生筛选变量 + 3 个命名共享集合（`high_risk_unassigned`、`high_value_active`、`pending_approvals`） | 表格、图表、Agent 订阅同一集合，保证数字一致 |
| **Actions（治理动作）** | Ontology Actions | 7 个动作，统一入口校验角色权限、参数与业务 Guardrails | 禁止绕过 Action 直接改库 |
| **Business Approvals（业务审批）** | Action Approvals / Workflow | 高价值订单（≥ $3,000）关闭需 `request_close_order` → `approve_request` / `reject_request` | **职责分离（SoD）**：申请人不能自审；批准时二次校验订单状态 |
| **Schema Proposals（模型变更审批）** | Ontology Branch / Review & Merge | 提交新增属性提案 → `ontology_admin` 审批 → 版本升级 + 原子物化新列 | 模型变更与代码一样需要评审与版本管理 |
| **RBAC & Audit（权限与审计）** | Permissions / Audit Trail | 4 种角色；`action_audit_log` 记录成功/拦截、关联审批单及 **before / after 变更值** | 监管与复盘要求“谁在什么授权下改了什么” |
| **Lineage（全链路血缘）** | Dataset / Field / Instance Lineage | `lineage.py`：全局拓扑（31 节点）、字段级映射、单订单端到端实例血缘时间线 | 每个数字都能回答“从哪来、经过什么转换” |
| **Agent Tools（智能体接入）** | AIP / OSDK / Tool Calling | 8 个白名单工具 + Manifest + 调用日志；支持 OpenAI 兼容 LLM 与离线兜底 | 不给 LLM 裸 SQL，只给受治理的本体工具 |

### 5. 快速开始

只需 **Python 3.10+**，无需 `pip install` 任何第三方包：

```bash
git clone <your-repo-url>
cd palantir-ontology-demo
python run.py
```

打开浏览器访问 **http://127.0.0.1:8000**。零基础同学建议对照 **[图文实操教程](docs/BEGINNER_GUIDE.md)** 逐层体验。

```bash
python run.py --rebuild   # 重新执行数据管道并重建本体索引
python run.py --port 8080 # 指定端口
python ontology.py        # 运行高价值订单审批与职责分离自测
```

### 6. 推荐演示脚本（10 分钟讲透本体）

1. **数据集成与血缘（Part 1 → 血缘图谱）**：查看两套订单 CSV 的列名/日期差异，点击“重新运行管道”；进入 **血缘图谱**，查看原始字段到 `Order.total_amount`、`risk_level` 的派生链路。
2. **高价值订单审批与职责分离（Part 3 → Part 4）**：
   - 在 Workshop 点击 **高价值未关闭 (≥$3k)**，选中一笔订单；直接点 **Close** 会被拦截。
   - 点击 **申请关闭审批** 提交（当前用户 `manager-1`）。
   - 进入 **Part 4 · 审批与治理**：直接点“批准”会被**职责分离（SoD）**拦截；将右上角用户切换为 **`approver-1`** 后批准，订单关闭成功，审计日志记录完整前后值。
3. **本体模型变更审批（Part 2）**：以 `manager-1` 提交新增属性提案（如 `Order.customer_tier`）；自己切换到管理员尝试合并会被“作者不能自审”拦截；切换为 **`admin-1`** 合并后，本体升级至 `v2`，新列立即可被 Agent 查询。
4. **共享 Object Set 一致性**：勾选 `open` 或拖动到期天数滑块，观察 KPI、饼图、柱状图、表格同步变化；点击顶部 **Object Set** 查看底层查询定义。
5. **Agent 工具调用（Agent 接入）**：依次提问“帮我查询一下未指派的订单” → “把第一个订单转派给 Alex Rivera” → “这个订单属于哪个客户？” → “当前有哪些待审批申请？”，观察右侧工具调用链与权限拦截。

### 7. 配置真实 LLM（可选）

默认支持 OpenAI 兼容接口（如 SiliconFlow），不配置时自动使用本地离线规划器。

```bash
cp agent.local.example.json output/agent.local.json
# 编辑 output/agent.local.json 填入你的 api_key
```

或使用环境变量（优先级更高）：

```bash
export AGENT_LLM_BASE_URL="https://api.siliconflow.cn/v1"
export AGENT_LLM_API_KEY="sk-your-key"
export AGENT_LLM_MODEL="deepseek-ai/DeepSeek-V4.1-Flash"
export AGENT_LLM_PROVIDER="siliconflow"
python run.py
```

> **安全提示**：`output/` 与 `agent.local.json` 已在 `.gitignore` 中忽略，请勿将真实 API Key 提交到仓库。LLM 调用失败时会自动降级到离线规划器并显示警告。

### 8. 目录结构与 License

```text
palantir-ontology-demo/
├── data/                     # 原始订单/客户 CSV（源自 manuelbomi）+ 员工/仓库主数据
├── docs/ARCHITECTURE.md      # 状态机、血缘模型、Agent 安全与行业迁移指南
├── static/                   # 原生前端（Workshop / 审批 / 血缘 / Agent 控制台）
├── pipeline.py               # Part 1：多源清洗、关联、Union、主数据集成
├── ontology.py               # Part 2 & 4：对象/关系/派生/审批/模型提案/审计
├── lineage.py                # 全局、字段级、实例级血缘服务
├── agent.py                  # 8 个 Agent 工具、Manifest、LLM/离线运行时
├── server.py                 # 零依赖 HTTP API 服务
├── run.py                    # 一键启动入口
├── agent.local.example.json  # LLM 配置模板
└── requirements.txt          # 零依赖说明
```

采用 [MIT License](LICENSE) 开源（同时保留 `manuelbomi` 原版案例与数据集的版权声明）。详细设计见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

---

## English

### 1. Original Source & Acknowledgements

The **business scenario, order data model, and 4-part learning structure** of this project are adapted from the open-source Palantir Foundry tutorial series by **Emmanuel Oyekanlu ([@manuelbomi](https://github.com/manuelbomi))** (MIT License):

| Part | Upstream Repository | Original Content | Implementation in This Repo |
|---|---|---|---|
| Part 1 | [palantir-foundry-data-pipelines](https://github.com/manuelbomi/palantir-foundry-data-pipelines) | Pipeline Builder walkthrough + 3 sample order/customer CSVs | Executable stdlib ETL pipeline (clean, join, union) reusing the 3 original CSVs |
| Part 2 | [palantir-foundry-ontology](https://github.com/manuelbomi/palantir-foundry-ontology) | Ontology Manager walkthrough for the `Order` object | Metadata-driven object indexing, derived properties, and bidirectional link traversal |
| Part 3 | [palantir-foundry-workshop-apps](https://github.com/manuelbomi/palantir-foundry-workshop-apps) | No-code fulfillment dashboard in Workshop | Vanilla JS + SVG implementation of the single-filtered-Object-Set dashboard pattern |
| Part 4 | [palantir-foundry-fde-playbook](https://github.com/manuelbomi/palantir-foundry-fde-playbook) | FDE playbook + conceptual Reassign / Close Actions | Executable governed Actions, extended with approvals, lineage, schema proposals, and Agent tools |

**Original extensions in this repository:**
- Turns the screenshot-based tutorial into a **runnable, zero-dependency local application** (`python run.py`).
- Adds `Employee`, `Facility`, and ontology-native `ApprovalRequest` object types, 4 link types, derived properties (`total_amount`, `risk_level`), and 3 shared object sets.
- Adds a **high-value order close approval workflow** (separation of duties + before/after audit diffs), **ontology schema proposals** (simulating Ontology Branches), and a **3-level lineage graph** (dataset, field, instance).
- Adds a **tool-governed Agent layer** (8 allowlisted tools + manifest + trace), supporting OpenAI-compatible LLMs (e.g., SiliconFlow DeepSeek) with an automatic offline fallback.
- This is an independent educational/reference project and is **not affiliated with or endorsed by Palantir Technologies**.

### 2. Why This Is a Typical FDE Ontology Solution

Most enterprises don't lack data—they suffer from **fragmented systems of record** (e.g., post-merger order books with incompatible schemas and customer IDs), where BI dashboards, operational tools, and AI agents each interpret the business differently.

An Ontology establishes a single, governed semantic layer between raw data and consumers:
- **Integrate (Upstream):** Clean, standardize, and unify sources with lineage preserved.
- **Model (Core):** Turn table rows into business objects with identity (primary key), human-readable titles, typed properties, derived attributes, and explicit relationships (links).
- **Operationalize & Govern (Downstream):** Apps, approval workflows, and AI agents share the exact same object definitions. All mutations go through governed Actions enforcing RBAC, guardrails, approvals, and audit trails.

### 3. Architecture

```mermaid
flowchart LR
    subgraph Sources["1. Systems of Record"]
        A1[Company A Orders CSV]
        A2[Company B Orders CSV]
        A3[Customer Crosswalk]
        A4[Employee & Facility Masters]
    end

    subgraph Pipeline["2. Pipeline (pipeline.py)"]
        B1[Clean & Standardize]
        B2[Join Customer Crosswalk]
        B3[Union & Route Facility]
        B4[(4 Deployed Datasets)]
    end

    subgraph Ontology["3. Ontology (ontology.py)"]
        C1[5 Object Types: Order, Customer,<br/>Employee, Facility, ApprovalRequest]
        C2[Derived: total_amount, risk_level]
        C3[4 Link Types]
        C4[3 Shared Object Sets]
        C5[Schema Proposals]
    end

    subgraph Governance["4. Governance & Apps"]
        D1[Workshop Dashboard]
        D2[Approval Queue (SoD)]
        D3[End-to-End Lineage]
        D4[Before/After Audit Log]
    end

    subgraph Agent["5. Agent Layer (agent.py)"]
        E1[8 Governed Tools + Manifest]
        E2[LLM Function Calling / Offline Fallback]
    end

    Sources --> Pipeline --> Ontology
    Ontology --> D1 & D2 & D3
    Ontology --> E1 --> E2
    D2 -. governed write-back .-> C1
    E2 -. tools only, no raw SQL .-> Ontology
```

### 4. Ontology Capability Matrix

| Concept | Foundry Equivalent | Implementation Here | FDE Design Rationale |
|---|---|---|---|
| **Object Types** | Ontology Manager | 5 types: `Order`, `Customer`, `Employee`, `Facility`, `ApprovalRequest` | Model business nouns, not raw tables |
| **Properties & Identity** | Primary Key / Title Property | `Order` PK `order_id`, Title `item_name`; typed properties | Keys match business grain; titles are human-readable |
| **Derived Properties** | Computed Properties | `total_amount = quantity * unit_price`; `risk_level` buckets | Centralize business logic in one semantic layer |
| **Link Types** | Link Types / Foreign Keys | `CustomerOrders`, `EmployeeAssignedOrders`, `FacilityOrders`, `OrderApprovalRequests` | Explicit keys, directions, and cardinality—no name-guessing joins |
| **Object Sets** | Object Set Variables / Saved Sets | Derived filter state + 3 saved sets (`high_risk_unassigned`, `high_value_active`, `pending_approvals`) | Tables, charts, and agents subscribe to the same set for consistent numbers |
| **Actions** | Ontology Actions | 7 governed actions with RBAC, parameter checks, and guardrails | No direct database writes from apps or agents |
| **Business Approvals** | Action Approvals / Workflows | Orders ≥ $3,000 require `request_close_order` → `approve_request` / `reject_request` | **Separation of duties**: no self-approval; re-validate target state at approval time |
| **Schema Proposals** | Ontology Branch / Review & Merge | Propose new property → `ontology_admin` review → version bump + atomic column materialization | Treat ontology changes like code reviews |
| **RBAC & Audit** | Permissions / Audit Trail | 4 roles; `action_audit_log` records outcomes, linked approval IDs, and **before/after diffs** | Answer "who changed what, under whose authority" |
| **Lineage** | Dataset / Field / Instance Lineage | `lineage.py`: 31-node topology graph, field mappings, and per-order governance timeline | Every number is traceable back to source and transformation |
| **Agent Tools** | AIP / OSDK / Function Calling | 8 allowlisted tools + manifest + tool logs; OpenAI-compatible LLM + offline fallback | Never expose raw SQL to LLMs; expose governed ontology tools |

### 5. Quick Start

Requires **Python 3.10+** only—no `pip install` needed:

```bash
git clone <your-repo-url>
cd palantir-ontology-demo
python run.py
```

Open **http://127.0.0.1:8000** in your browser. New to Ontology? Follow the illustrated step-by-step guide in **[docs/BEGINNER_GUIDE.md](docs/BEGINNER_GUIDE.md)** (Chinese).

```bash
python run.py --rebuild   # Re-run pipeline and rebuild ontology indexes
python run.py --port 8080 # Custom port
python ontology.py        # Self-test for high-value approval & separation of duties
```

### 6. 10-Minute Demo Walkthrough

1. **Integration & Lineage (Part 1 → Lineage):** Inspect the schema differences between the two order CSVs, re-run the pipeline, then open **Lineage** to trace `Order.total_amount` and `risk_level` back to raw columns.
2. **High-Value Approval & SoD (Part 3 → Part 4):**
   - In Workshop, click **高价值未关闭 (≥$3k)** and select an order. Clicking **Close** directly is rejected.
   - Click **申请关闭审批** to submit a request as `manager-1`.
   - Go to **Part 4**: approving as `manager-1` is blocked by **separation of duties**. Switch the top-right user to **`approver-1`** and approve—the order closes and the audit log captures before/after values.
3. **Schema Proposal (Part 2):** As `manager-1`, propose a new property (e.g., `Order.customer_tier`). Self-merging is rejected; switch to **`admin-1`** to merge, bumping the ontology to `v2` and making the new column immediately queryable by the Agent.
4. **Shared Object Set Consistency:** Toggle `open` or move the days-until-due slider; watch KPIs, pie/bar charts, and the table update in lockstep. Click **Object Set** in the top bar to inspect the query definition.
5. **Agent Tool Calling (Agent 接入):** Ask: *"帮我查询一下未指派的订单"* → *"把第一个订单转派给 Alex Rivera"* → *"这个订单属于哪个客户？"* → *"当前有哪些待审批申请？"* and inspect the tool trace.

### 7. LLM Configuration (Optional)

Supports any OpenAI-compatible endpoint (e.g., SiliconFlow). Falls back to a local offline planner if unconfigured or on API error.

```bash
cp agent.local.example.json output/agent.local.json
# Edit output/agent.local.json and set your api_key
```

Or via environment variables (take precedence):

```bash
export AGENT_LLM_BASE_URL="https://api.siliconflow.cn/v1"
export AGENT_LLM_API_KEY="sk-your-key"
export AGENT_LLM_MODEL="deepseek-ai/DeepSeek-V4.1-Flash"
export AGENT_LLM_PROVIDER="siliconflow"
python run.py
```

> **Security:** `output/` and `agent.local.json` are gitignored. Never commit real API keys. Failed LLM calls fall back to the offline planner with an explicit warning banner.

### 8. Project Structure & License

```text
palantir-ontology-demo/
├── data/                     # Original order/customer CSVs (from manuelbomi) + employee/facility masters
├── docs/ARCHITECTURE.md      # State machines, lineage model, agent security, industry playbook (中文)
├── static/                   # Vanilla JS frontend (Workshop / Approvals / Lineage / Agent Console)
├── pipeline.py               # Part 1: multi-source clean, join, union, master data integration
├── ontology.py               # Part 2 & 4: objects, links, derived props, approvals, schema proposals, audit
├── lineage.py                # Dataset, field-level, and instance-level lineage service
├── agent.py                  # 8 agent tools, manifest, LLM / offline runtime
├── server.py                 # Zero-dependency HTTP API server
├── run.py                    # One-command entrypoint
├── agent.local.example.json  # LLM config template
└── requirements.txt          # Zero-dependency note
```

Licensed under the [MIT License](LICENSE) (retaining the upstream copyright notice for `manuelbomi`'s original case study and datasets). See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for deep-dive design notes.
