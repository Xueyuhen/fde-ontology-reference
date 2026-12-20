# FDE Ontology Reference Architecture

> 一个可本地运行、零第三方依赖的 **Palantir Foundry 风格本体（Ontology）参考工程**，覆盖 FDE（Forward Deployed Engineer）交付企业级本体解决方案所需的典型能力：**多源集成、语义建模、派生属性、共享 Object Set、业务审批（SoD）、模型变更审批、全链路血缘、RBAC 审计与 Agent 工具接入**。

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
![Dependencies](https://img.shields.io/badge/Dependencies-Zero-success)
![License](https://img.shields.io/badge/License-MIT-blue)
![LLM](https://img.shields.io/badge/Agent-OpenAI_Compatible_%2F_Offline-purple)

**English TL;DR:** A self-contained, zero-dependency reference implementation of a Palantir Foundry-style Ontology for Forward Deployed Engineers. It demonstrates the full lifecycle—data integration, semantic object/link modeling, derived properties, shared object sets, governed actions with approval workflows (separation of duties), ontology schema proposals, end-to-end lineage (dataset / field / instance), audit diffs, and a tool-governed Agent layer (OpenAI-compatible function calling with an offline fallback). Runs locally with a single `python run.py`.

---

## 一、为什么这是典型的 FDE 本体解决方案？

企业数字化最常见的困境不是“没有数据”，而是：**并购或系统拆分后，多套系统口径不一；报表、业务系统和 AI 各自解释业务，数字对不上、操作不可控、出了问题查不清来源。**

本体（Ontology）的核心价值，是在原始数据与业务应用/AI 之间建立一个**统一的、可操作的、受治理的业务语义层**：

- **上游（集成）**：清洗并统一异构数据源，保留血缘。
- **核心（语义）**：把“表中的行”定义为业务对象（Object），明确身份（主键）、显示名（Title）、属性、派生规则与对象关系（Link）。
- **下游（消费与写回）**：应用、审批流和 Agent 共享同一套对象定义；所有写回必须经过受权限与业务规则（Guardrails）约束的 Action，并留下审计与前后值。

本工程以“企业并购后的订单履约”为案例，完整实现了这一闭环，可直接作为 FDE 方案设计、客户 PoC 或本体学习的参考模板。

## 二、总体架构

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
        C1[Object Types: Order / Customer<br/>Employee / Facility / ApprovalRequest]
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

## 三、本体典型能力覆盖矩阵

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
| **Agent Tools（智能体接入）** | AIP / OSDK / Tool Calling | 8 个白名单工具 + Manifest + 调用日志；支持 SiliconFlow / OpenAI 兼容 LLM 与离线兜底 | 不给 LLM 裸 SQL，只给受治理的本体工具 |

## 四、快速开始

只需 **Python 3.10+**，无需 `pip install` 任何第三方包：

```bash
git clone <your-repo-url>
cd palantir-ontology-demo
python run.py
```

打开浏览器访问 **http://127.0.0.1:8000**。

常用命令：

```bash
python run.py --rebuild   # 重新执行数据管道并重建本体索引
python run.py --port 8080 # 指定端口
python ontology.py        # 运行高价值订单审批与职责分离自测
```

## 五、推荐演示脚本（10 分钟讲透本体）

1. **数据集成与血缘（Part 1 → 血缘图谱）**
   查看两套订单 CSV 的列名/日期差异，点击“重新运行管道”；进入 **血缘图谱**，查看从原始字段到 `Order.total_amount`、`risk_level` 的派生链路。
2. **高价值订单审批与职责分离（Part 3 → Part 4）**
   - 在 Workshop 点击共享集合 **高价值未关闭 (≥$3k)**，选中一笔订单。
   - 直接点 **Close**：被拦截，提示需提交审批。
   - 点击 **申请关闭审批** 并提交（当前用户为 `manager-1`）。
   - 进入 **Part 4 · 审批与治理**：直接点“批准”会被**职责分离（SoD）**拦截；将右上角用户切换为 **`approver-1`** 后再次批准，订单关闭成功，审计日志记录完整前后值。
3. **本体模型变更审批（Part 2）**
   - 以 `manager-1` 提交一个新增属性提案（如 `Order.customer_tier`）。
   - 自己切换到管理员尝试合并会被“作者不能自审”拦截；切换为 **`admin-1`** 合并后，本体升级至 `v2`，新列立即可被 Agent 查询。
4. **共享 Object Set 一致性（Object Set → Part 3）**
   勾选 `open` 或拖动到期天数滑块，观察 KPI、饼图、柱状图、表格同步变化；点击顶部 **Object Set** 查看底层查询定义。
5. **Agent 工具调用（Agent 接入）**
   依次提问：“帮我查询一下未指派的订单” → “把第一个订单转派给 Alex Rivera” → “这个订单属于哪个客户？” → “当前有哪些待审批申请？”，观察右侧工具调用链与权限拦截。

## 六、配置真实 LLM（可选）

默认支持配置 OpenAI 兼容接口（如 SiliconFlow），不配置时自动使用本地离线规划器。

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

## 七、目录结构

```text
palantir-ontology-demo/
├── data/                     # 5 个原始/主数据 CSV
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

## 八、从本地原型到生产环境

本工程用于清晰展示本体架构思想。生产落地时：

- 在 **Palantir Foundry** 中，可将 `pipeline.py` 映射为 Pipeline Builder / Code Repositories，`ontology.py` 映射为 Ontology Manager / Actions / Branches，`static/` 映射为 Workshop，`agent.py` 映射为 AIP Agents / OSDK。
- 在 **自建开源栈** 中，可将 SQLite 替换为 PostgreSQL / 图数据库，将本地用户切换替换为 SSO / OIDC，并补充行级/列级权限与审批通知（邮件/IM）。

详细设计见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## License

[MIT](LICENSE)
