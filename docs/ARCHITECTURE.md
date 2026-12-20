# FDE 本体参考架构设计文档

> 原版业务案例与订单数据集源自 Emmanuel Oyekanlu（[@manuelbomi](https://github.com/manuelbomi)）的 Palantir Foundry 四部曲教程（MIT License），详见根目录 `README.md` 的“原版来源与致谢”。本文所述审批流、模型提案、三级血缘与 Agent 工具层为本仓库的扩展实现。

本文深入说明本仓库的领域模型、审批状态机、血缘模型、Agent 安全边界，以及如何将该模式迁移到其他行业或 Palantir Foundry 平台。

---

## 1. 分层架构与职责边界

| 层级 | 模块 | 核心职责 | 不允许做的事 |
|---|---|---|---|
| **集成层** | `pipeline.py` | 源数据 profiling、清洗、类型标准化、主数据关联、Union、物化 | 在 Union 时才临时修补列名；丢失来源标识 |
| **语义层** | `ontology.py` | Object/Link 定义、身份与 Title、派生属性、对象索引、共享 Object Set | 把内部技术列直接暴露为业务概念而不加裁剪 |
| **治理层** | `ontology.py` (Actions / Approvals / Schema) | 权限校验、业务 Guardrails、审批流、模型变更评审、前后值审计 | 在应用前端或 Agent 提示词里“约定”安全规则 |
| **血缘层** | `lineage.py` | 数据集血缘、字段级映射、实例级转换与治理时间线 | 手工维护与实际代码脱节的静态文档 |
| **智能层** | `agent.py` | 工具发现（Manifest）、白名单查询、关系遍历、受治理写回、调用审计 | 向 LLM 开放任意 SQL 或数据库连接 |
| **应用层** | `server.py` + `static/` | Workshop 仪表盘、审批工作台、血缘图谱、Agent 调试台 | 各自重新定义“什么是高危订单” |

---

## 2. 领域模型（ER 与 Link Types）

```mermaid
erDiagram
    CUSTOMER ||--o{ ORDER : "CustomerOrders (consolidated_customer_id)"
    EMPLOYEE ||--o{ ORDER : "EmployeeAssignedOrders (assignee_employee_id)"
    FACILITY ||--o{ ORDER : "FacilityOrders (facility_id)"
    ORDER ||--o{ APPROVAL_REQUEST : "OrderApprovalRequests (target_order_id)"

    ORDER {
        string order_id PK
        string item_name "Title"
        string status "open / assigned / closed"
        string assignee
        string assignee_employee_id FK
        string consolidated_customer_id FK
        string facility_id FK
        int quantity
        float unit_price
        float total_amount "Derived"
        string risk_level "Derived"
    }
    CUSTOMER {
        string consolidated_customer_id PK
        string customer_name "Title"
        string officegoods_customer_id
        string bureau_customer_id
    }
    EMPLOYEE {
        string employee_id PK
        string name "Title"
        string role
        bool active
        string home_facility_id
    }
    FACILITY {
        string facility_id PK
        string facility_name "Title"
        string region
        int daily_capacity
    }
    APPROVAL_REQUEST {
        string approval_id PK
        string title "Title"
        string action_type
        string target_order_id FK
        string status "pending / approved / rejected"
        string requester
        string approver
        string payload "JSON"
    }
```

### 关键设计决策

1. **为什么保留 `assignee` 名称又新增 `assignee_employee_id`？**
   原始系统只存姓名字符串，存在重名与离职风险。在索引期通过 `Employee.name → employee_id` 解析出外键，既兼容原始展示，又让 `EmployeeAssignedOrders` 关系可遍历、可统计负载。
2. **为什么 `ApprovalRequest` 是本体原生对象（`ontology_native`）？**
   并非所有对象都来自外部 CSV。审批单、评论、任务等运营对象天然产生在业务过程中，作为一等公民纳入本体，才能与 `Order` 建立 Link 并参与权限和血缘治理。
3. **为什么派生属性在索引期物化？**
   `total_amount` 与 `risk_level` 被 Workshop 筛选、表格排序、审批阈值和 Agent 查询高频共用。在索引期统一计算，保证口径唯一且查询高效；规则同时记录在元数据 `expression` 与血缘中。

---

## 3. 高价值订单关闭审批状态机

金额阈值：`HIGH_VALUE_THRESHOLD = 3000.0`。

```mermaid
stateDiagram-v2
    [*] --> Active: 订单履约中 (open / assigned)
    Active --> Reassign: reassign_order\n(校验在职员工)
    Reassign --> Active: assignee 更新
    Active --> Closed: close_order\n(金额 < $3,000 且负责人非空)
    Active --> PendingApproval: request_close_order\n(高价值订单 / 创建 ApprovalRequest)
    PendingApproval --> PendingApproval: 自审拦截 (SoD)\n或重复提交拦截
    PendingApproval --> Closed: approve_request\n(Approver 角色 + 非本人 + 二次校验)
    PendingApproval --> Active: reject_request\n(驳回，订单保持原状)
    Closed --> [*]
```

### 治理要点

- **职责分离（Separation of Duties）**：即使申请人同时拥有 `approver` 角色，只要 `actor == requester`，系统依然拒绝批准。
- **批准时二次校验（Re-validation on Commit）**：提交审批后订单状态可能变化（例如已被他人关闭或取消分配），批准时必须重新读取最新订单状态并校验 Guardrails，防止“审批时的快照”与“执行时的现实”不一致。
- **完整证据链**：`request_close_order`、`approve_request` / `reject_request`、`close_order` 写入同一条审计链，通过 `approval_id` 关联，并记录 `before_value` / `after_value`。

---

## 4. 本体模型变更审批（Schema Proposals）

模拟 Foundry 的 Ontology Branch + Pull Request：

1. 工程师/经理调用 `propose_property`：校验对象存在、属性名合法且未重复，提案写入 `output/ontology_overlay.json`（`pending`）。
2. 本体管理员调用 `review_schema_proposal`：
   - 仅 `ontology_admin` 角色可审批，且不能审批本人提案。
   - `reject`：记录原因，不影响生产本体。
   - `approve`：在同一事务内完成三件事——追加到 `added_properties`、`version + 1`、对目标对象表执行 `ALTER TABLE ... ADD COLUMN` 立即物化。
3. 后续查询（Workshop / Agent `objects_query`）自动识别新属性，无需重启服务。

---

## 5. 血缘模型（Lineage）

血缘不是一张静态图片，而是由代码与元数据动态生成的三类视图：

1. **架构/数据集血缘（`GET /api/lineage`）**
   节点分为 5 层：`source`（5 个 CSV）→ `transform`（Clean / Join / Union / Index）→ `dataset`（中间集与物化集）→ `object_type`（5 类对象）→ `consumer / action`（Workshop、Agent、Actions）。
2. **字段级血缘（Field-level Lineage）**
   显式记录关键字段的上游来源与转换表达式，例如：
   - `Order.order_id` ← `orders_office_goods.csv:orderId` / `orders_bureau_transactional_system.csv:order_id`（重命名、去空）
   - `Order.assignee_employee_id` ← `orders_*.csv:assignee` + `employees.csv:name`（索引期解析外键）
   - `Order.total_amount` ← `quantity`, `unit_price`（派生公式）
3. **实例级血缘（`GET /api/lineage/instance/<type>/<id>`）**
   针对单笔订单，串联其来源 CSV、客户 Crosswalk 映射、履约中心路由、派生计算结果，以及该订单和其关联审批单的全部 Action 审计时间线。

---

## 6. Agent 安全模型：为什么是 Tool-Governed，而不是 Text-to-SQL？

让大模型直接生成 SQL 查询企业数据库存在三类风险：**口径幻觉**（猜错 JOIN 字段或状态枚举）、**越权读写**（绕过业务校验）、**不可审计**（无法区分人与 AI 的操作边界）。

本仓库采用 **Tool-Governed Agent** 模式：

- **语义发现**：Agent 通过 `GET /api/agent/manifest` 获取对象、属性、关系、动作及业务描述。
- **最小权限工具集**：仅暴露 8 个结构化工具。属性名、操作符、表名均在服务端白名单校验，所有值参数化绑定。
- **写回收口**：任何修改只能调用 `actions_invoke`，与人类点击 Workshop 按钮走完全相同的权限、SoD、Guardrails 与审计代码路径。
- **双重审计**：`agent_tool_log` 记录“哪个 Agent 以什么角色调用了什么工具、耗时与结果”；`action_audit_log` 记录“业务对象发生了什么变更”。
- **可观测性**：每次对话返回 `trace`，前端可视化展示完整推理与工具调用链。

---

## 7. 迁移到其他行业（FDE 换名词方法论）

本体架构的价值在于**模式可复用，只需替换名词与规则**：

| 行业 | Object Types | 派生属性 | 高风险审批场景 | Agent 典型任务 |
|---|---|---|---|---|
| **智能运维** | `Alert`、`Service`、`Owner`、`Cluster`、`ChangeApproval` | `sla_remaining`、`blast_radius` | 关闭 P0 告警或执行回滚需审批 | 聚合未认领告警、推荐值班人、查询告警血缘 |
| **医疗** | `Encounter`、`Patient`、`Doctor`、`Ward`、`DischargeApproval` | `los_days`、`risk_score` | 高费用出院或转院审批 | 查询待出院患者、床位负载、转运审批 |
| **金融风控** | `Transaction`、`Account`、`Analyst`、`Case`、`EscalationApproval` | `risk_score`、`exposure` | 大额误报关闭需主管复核 | 筛选高危未分配案件、查询资金链路血缘 |
| **制造** | `WorkOrder`、`Supplier`、`Technician`、`Plant`、`MaintenanceApproval` | `downtime_cost`、`health_score` | 关键产线停机检修审批 | 预测性维护派单、追溯设备异常来源 |

### 迁移步骤

1. **Integrate**：梳理“同一业务、多套系统”的数据源，统一主键与主数据映射。
2. **Model**：定义 3~5 个核心名词的 Object Type、主键、Title、派生属性与 Link Types。
3. **Operationalize**：用共享 Object Set 搭建角色工作台，确保图表与明细一致。
4. **Govern**：找出“错了代价高”的写回操作，配置角色权限、Guardrails、审批与审计。
5. **Extend with AI**：将上述能力通过 Manifest 暴露给 Agent，让 AI 在同等治理下查询与执行。
