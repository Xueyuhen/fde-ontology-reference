# 零基础读懂 FDE 本体工程：从全景架构到一步步实操

> **适合谁看**：完全没接触过 Palantir Foundry、没做过数据建模，甚至不太写代码的同学。
> **需要多久**：阅读约 20 分钟，跟着动手点一遍约 15 分钟。
> **读完你能收获什么**：不仅能把这个 Demo 跑起来、讲清楚每个按钮是干什么的，还能向别人解释清楚“本体（Ontology）到底是什么、为什么企业需要它、FDE 是怎么交付它的”。

---

## 目录

1. [先用一个故事搞懂：什么是“本体”？](#1-先用一个故事搞懂什么是本体)
2. [整体架构鸟瞰：五层结构各管什么？](#2-整体架构鸟瞰五层结构各管什么)
3. [启动工程与认识操作界面](#3-启动工程与认识操作界面)
4. [Part 1 数据管道：把两本乱账合成一本明白账](#4-part-1-数据管道把两本乱账合成一本明白账)
5. [Part 2 本体建模：给数据赋予业务含义](#5-part-2-本体建模给数据赋予业务含义)
6. [Part 3 Workshop 应用：一个筛选器如何驱动全屏](#6-part-3-workshop-应用一个筛选器如何驱动全屏)
7. [Part 4 动作、业务审批与审计：让系统敢操作、可追溯](#7-part-4-动作业务审批与审计让系统敢操作可追溯)
8. [本体模型变更审批：改表结构也要走评审](#8-本体模型变更审批改表结构也要走评审)
9. [血缘图谱：给每个数字“查户口”](#9-血缘图谱给每个数字查户口)
10. [Agent 接入：让 AI 在规矩内帮你干活](#10-agent-接入让-ai-在规矩内帮你干活)
11. [架构图工具怎么选（Mermaid / D2 / LikeC4）](#11-架构图工具怎么选)
12. [常见问题 FAQ 与名词速查表](#12-常见问题-faq-与名词速查表)

---

## 1. 先用一个故事搞懂：什么是“本体”？

### 1.1 故事背景：公司并购后，两本对不上的账

假设你所在的公司收购了一家竞争对手。老板要求：“明天给我一份全公司的订单履约看板，看看哪些订单快超时了、谁还没人管。”

结果你拿到三张表（就在本项目的 `data/` 文件夹里）：

- **公司 A 的订单表**（`orders_office_goods.csv`，746 行）：订单号叫 `orderId`，到期日叫 `dueDateTime`，客户编号是 `A56613925` 这种短号。
- **公司 B 的订单表**（`orders_bureau_transactional_system.csv`，746 行）：订单号叫 `order_id`，到期日叫 `order_due_date`，客户编号是一长串 UUID（如 `c3bd1328-d18b-...`）。
- **客户对照表**（`consolidated_customers.csv`，59 行）：记录了 A 公司客户号、B 公司客户号和统一客户号之间的对应关系。

如果你只是简单地把两张订单表上下拼在一起，马上就会出问题：
1. 列名不一样，拼不起来；
2. 同一个客户在 A、B 两表里的编号不同，算“客户订单数”时会把一个人拆成两个人；
3. 运营经理想关闭一笔大订单，财务要求“超过 3000 美元必须主管审批”，但表格里根本没有审批和权限的概念；
4. 老板问：“看板上这个 139 是怎么算出来的？”你很难一眼说清它来自哪张表、经过了哪些处理。

### 1.2 本体（Ontology）就是企业的“数字孪生业务层”

**Palantir Foundry 的本体（Ontology）**，就是在“冷冰冰的数据表”和“业务人员/AI 要用的系统”之间，加了一层**统一的业务翻译官 + 规则管家**：

| 生活化类比 | 本体概念 | 在本 Demo 中的具体例子 |
|---|---|---|
| **一种业务事物的“标准档案模板”** | **Object Type（对象类型）** | `Order`（订单）、`Customer`（客户）、`Employee`（员工）、`Facility`（履约中心）、`ApprovalRequest`（审批单） |
| **档案的唯一编号** | **Primary Key（主键）** | 订单的唯一编号 `order_id`（不能用客户号当主键，因为一个客户有多笔订单） |
| **档案封面给人看的名字** | **Title Property（显示名）** | `item_name`（商品名，如 `30" Monitor`），比一长串 UUID 好读 |
| **档案里的具体字段** | **Property（属性）** | 状态 `status`、负责人 `assignee`、距到期天数 `days_until_due` |
| **自动算出来的字段** | **Derived Property（派生属性）** | `total_amount = 数量 × 单价`；`risk_level`（按到期天数自动分高/中/低风险） |
| **档案之间的“关系线”** | **Link Type（关系类型）** | “一个客户有多笔订单”“一名员工负责多笔订单” |
| **按条件圈出来的一组档案** | **Object Set（对象集合）** | “7 天内到期且无人认领的高危订单”（共 36 笔） |
| **允许对档案执行的标准动作** | **Action（动作）** | `reassign_order`（转派）、`close_order`（关闭）、`request_close_order`（申请关闭审批） |
| **办事前必须满足的条件** | **Guardrail（前置校验规则）** | “没人负责的订单不许关闭”“已关闭的订单不许再转派” |
| **每份档案的“出身证明”** | **Lineage（血缘）** | 这笔订单来自公司 A 的 CSV，经过了清洗和客户表关联，上周由谁转派过 |

> **一句话总结**：数据库表关心“数据怎么存”，本体关心“**业务是什么、谁能对它做什么、出了问题怎么追溯**”。

---

## 2. 整体架构鸟瞰：五层结构各管什么？

先看这张全景图（文件位于 `docs/images/architecture-overview.svg`）：

![FDE 本体参考架构全景图](images/architecture-overview.svg)

### 2.1 五层结构的“人话”解释

```mermaid
flowchart LR
    A["① 数据源<br/>5 个 CSV 文件"] -->|"清洗、关联、合并"| B["② 数据管道<br/>pipeline.py"]
    B -->|"生成标准数据集"| C["③ 本体层<br/>ontology.py"]
    C -->|"提供统一对象查询"| D["④ Workshop 应用<br/>static/ + server.py"]
    C -->|"写回必须经过"| E["Action 与审批<br/>权限 / 校验 / 审计"]
    C -->|"提供血缘信息"| F["血缘服务<br/>lineage.py"]
    C -->|"仅暴露 8 个工具"| G["Agent 接入<br/>agent.py"]
```

| 层级 | 对应文件 | 它解决什么问题？ | 关键产出 |
|---|---|---|---|
| **① 数据源** | `data/*.csv` | 原始业务记录散落各处 | 5 个 CSV 文件 |
| **② 数据管道** | `pipeline.py` | 把脏数据、异构数据洗干净、对齐、合并 | `output/all_orders.csv` + SQLite 数据集表 |
| **③ 本体层（核心枢纽）** | `ontology.py` | 定义“什么是订单/客户/员工”，计算派生属性，管理动作、审批与模型变更 | 5 类对象、4 类关系、7 个 Action |
| **④ 应用与治理** | `server.py` + `static/` + `lineage.py` | 让人能看、能筛、能操作、能审批、能查来源 | 浏览器里的可视化系统 |
| **⑤ Agent 接入** | `agent.py` | 让大模型安全地查数据、走审批、执行动作 | 8 个工具 + 调用日志 Trace |

### 2.2 当你运行 `python run.py` 时，背后发生了什么？

```mermaid
sequenceDiagram
    participant U as 你（终端）
    participant R as run.py
    participant P as pipeline.py
    participant O as ontology.py
    participant S as server.py

    U->>R: python run.py
    R->>R: 检查 output/foundry_demo.db 是否存在
    alt 首次运行或加了 --rebuild
        R->>P: run_pipeline()
        P->>P: 读取 5 个 CSV → 清洗 → Join → Union
        P-->>R: 写入 all_orders.csv 和 SQLite 数据集表
        R->>O: index_ontology()
        O->>O: 生成 5 类对象表、计算派生属性、解析员工外键
    end
    R->>S: start_server(port=8000)
    S-->>U: 提示打开 http://127.0.0.1:8000
```

> **提示**：如果数据库已存在，直接运行 `python run.py` 会跳过重建（保留你之前的操作）；加 `--rebuild` 才会强制重跑管道。

---

## 3. 启动工程与认识操作界面

### 3.1 三步启动

1. 确认安装了 **Python 3.10 或更高版本**（不需要安装任何第三方库）：
   ```bash
   python --version
   ```
2. 进入项目目录并启动：
   ```bash
   cd palantir-ontology-demo
   python run.py
   ```
3. 看到终端输出 `请在浏览器打开: http://127.0.0.1:8000` 后，用 Chrome 或 Edge 打开该地址。

### 3.2 界面导览（从上到下）

- **最顶栏（黑色）**：
  - 左侧：当前所在视图名称。
  - 右侧：**当前操作人 / 角色** 下拉框（默认 `manager-1 · 履约经理`），以及 **重置演示数据** 按钮（一键恢复出厂设置，清空所有修改、审批和日志）。
- **第二栏（架构导航条）**：可以点击切换 7 个视图：
  `Part 1 数据管道` → `Part 2 本体建模` → `Object Set` → `Part 3 业务应用` → `Part 4 审批与治理` → `血缘图谱` → `Agent 接入`。
- **左侧筛选栏**（只在 `Part 3 业务应用` 显示）：状态、商品、履约中心、负责人、高价值开关、到期天数滑块。
- **右侧主区域**：展示当前视图的详细内容。

---

## 4. Part 1 数据管道：把两本乱账合成一本明白账

### 4.1 核心原则：先各自清洗，再关联，最后合并

如果直接合并两张结构不同的表，错误会纠缠在一起，半年后根本没法维护。FDE 的标准做法是：

```mermaid
flowchart TD
    A1["公司 A 订单 CSV"] --> B1["Clean A<br/>orderId → order_id<br/>dueDateTime → order_due_date<br/>日期统一为 YYYY-MM-DD"]
    A2["公司 B 订单 CSV"] --> B2["Clean B<br/>日期统一为 YYYY-MM-DD<br/>数值列转数字"]
    C["统一客户主表"] --> J1["Join A"]
    C --> J2["Join B"]
    B1 --> J1
    B2 --> J2
    J1 --> U["Union 合并<br/>共 1,492 行"]
    J2 --> U
    U --> M["物化输出 all_orders<br/>附加 source_system 和 facility_id"]
```

具体做了哪些清洗？
- **改列名**：把 A 表的 `orderId` 改成 `order_id`，`dueDateTime` 改成 `order_due_date`。
- **统一日期**：把 `7/30/2023` 转成标准的 `2023-07-30`。
- **保护主键**：过滤掉 `order_id` 为空的行。
- **关联客户**：A 表用 `officegoods_customer_id` 去客户主表查，B 表用 `bureau_customer_id` 去查，统一翻译成 `consolidated_customer_id` 和 `customer_name`。
- **打上来源标签**：A 表订单标记 `source_system = office_goods`，自动分配履约中心 `FAC-EAST`；B 表订单标记 `bureau_txn`，分配 `FAC-WEST`。
- **集成主数据**：把 14 名员工和 2 个履约中心也写入数据集表。

### 4.2 动手试一试

1. 点击顶部 **`Part 1 · 数据管道`**。
2. 看第 1 区“原始数据源”：黄色高亮的列名就是两套系统不一致的地方。
3. 点击右上角 **`重新运行管道 (Deploy)`**，观察第 2 区日志打印出每一步的行数变化，以及第 3 区 `all_orders` 的前 30 行预览。

---

## 5. Part 2 本体建模：给数据赋予业务含义

数据管道解决的是“数据对不对”，本体解决的是“**这些数据在业务上代表什么**”。

### 5.1 5 类对象（Object Types）与 4 类关系（Link Types）

```mermaid
erDiagram
    CUSTOMER ||--o{ ORDER : "CustomerOrders"
    EMPLOYEE ||--o{ ORDER : "EmployeeAssignedOrders"
    FACILITY ||--o{ ORDER : "FacilityOrders"
    ORDER ||--o{ APPROVAL_REQUEST : "OrderApprovalRequests"
```

| 对象类型 | 主键（唯一身份） | 显示名（给人看） | 数据来源 |
|---|---|---|---|
| `Order`（订单） | `order_id` | `item_name` | 管道产出的 `dataset_all_orders` |
| `Customer`（客户） | `consolidated_customer_id` | `customer_name` | `dataset_customers` |
| `Employee`（员工） | `employee_id` | `name` | `dataset_employees` |
| `Facility`（履约中心） | `facility_id` | `facility_name` | `dataset_facilities` |
| `ApprovalRequest`（审批单） | `approval_id` | `title` | **本体原生对象**（提交审批时自动创建） |

> **为什么要加 `Employee` 和 `Facility`？**
> 原始订单里只存了负责人姓名（如 `Alex Rivera`）。仅凭姓名无法区分重名，也不知道谁离职了。引入 `Employee` 对象后，索引时会自动把姓名解析成 `assignee_employee_id`，从而知道哪些员工在职、每个人手上有多少未关闭订单。

### 5.2 派生属性（Derived Properties）：算一次，处处用

在 `Order` 对象上定义了两个派生属性（定义见 `ontology.py`）：

1. **`total_amount`（订单总金额）** = `quantity × unit_price`
   - 例如：50 台显示器 × $60 = **$3,000**。
   - 它是后面“高价值订单是否需要审批”的判断依据。
2. **`risk_level`（风险等级）**：
   - 已关闭（`closed`）→ `none`（灰色）
   - 距到期 < 0 天 → `overdue`（已逾期）
   - 距到期 ≤ 7 天 → `high`（高危，红色）
   - 距到期 ≤ 30 天 → `medium`（中危，黄色）
   - 其余 → `low`（低危，绿色）

### 5.3 动手试一试：本体索引与对象网络

1. 点击顶部 **`Part 2 · 本体建模`**。
2. 看“对象关系网络”：4 张卡片分别展示了每条关系的两侧字段（例如 `Customer.consolidated_customer_id ── Order.consolidated_customer_id`）。
3. 往下滚动看“属性定义与派生规则”：带有 `派生` 标签的就是自动计算的字段。

---

## 6. Part 3 Workshop 应用：一个筛选器如何驱动全屏

### 6.1 最关键的设计模式：单一 Object Set 变量

很多新手做看板时，会让表格、饼图、柱状图各自去查一次数据库。一旦筛选逻辑写岔了，就会出现“表格显示 36 条，饼图却显示 139 条”的笑话。

Workshop 的做法是：**筛选器不直接连表格，而是先生成一个 `Filtered Object Set` 变量，再把这个变量同时喂给所有组件。**

```mermaid
flowchart LR
    F["左侧筛选面板<br/>Filter List"] -->|"生成"| V["Filtered Orders<br/>(Object Set 变量)"]
    V --> K["KPI 卡片"]
    V --> P["状态饼图"]
    V --> B["到期天数柱状图"]
    V --> T["订单明细表格"]
```

### 6.2 动手试一试：验证全屏数字一致

1. 点击顶部 **`Part 3 · 业务应用`**。
2. 在左侧勾选状态 **`open`**：
   - KPI 总数变为 **234**；
   - 饼图变成 100% 黄色圆环（234 笔 open）；
   - 表格变成 234 条。
3. 再把“距到期天数”滑块拖到 **7 天**：
   - KPI 总数变为 **36**；
   - 柱状图只在 `0-7 天` 显示 **36**；
   - 点击顶部导航条的 **`Object Set`**，可以查看当前筛选器生成的 JSON 定义。
4. 点击左侧 **`高危未指派订单`** 或 **`高价值未关闭 (≥$3k)`**（共 **309** 笔），体验一键应用共享 Object Set。
5. 点击表格中任意一行，右侧面板会显示该订单的完整属性，以及通过 Link Type 关联出来的 **Customer、Employee、Facility 和审批记录**。

---

## 7. Part 4 动作、业务审批与审计：让系统敢操作、可追溯

看板只能“看”还不够，业务人员需要在同一个页面里直接“干活”。但直接让前端改数据库非常危险——所以所有修改都必须走 **Ontology Action**。

### 7.1 四种角色（右上角可切换）

| 操作人 | 角色 | 能做什么 |
|---|---|---|
| `viewer-1` | 只读观察员 | 只能看，不能修改 |
| `manager-1` | 履约经理 | 转派订单、直接关闭低价值订单、提交高价值关闭审批 |
| `approver-1` | 履约主管 | 拥有经理权限 + **审批别人的申请** |
| `admin-1` | 本体管理员 | 拥有主管权限 + **审批本体模型变更** |

### 7.2 三条基本业务规则（Guardrails）

- 转派订单时：已关闭的订单不能转派；新负责人必须是在职员工（选 `Former Employee` 会被拦截）。
- 直接关闭订单时：没人负责的订单不能关闭；**金额 ≥ $3,000 的高价值订单不能直接关闭，必须先走审批**。

### 7.3 高价值订单关闭审批流程（含职责分离 SoD）

```mermaid
sequenceDiagram
    actor M as manager-1（履约经理）
    participant W as Workshop 详情页
    participant O as Ontology Action 层
    actor A as approver-1（履约主管）

    M->>W: 选中 $8,190 订单，点击 Close
    W->>O: close_order
    O-->>M: 拦截：金额 ≥ $3,000，请先提交审批
    M->>W: 点击“申请关闭审批”并提交
    W->>O: request_close_order
    O->>O: 创建 ApprovalRequest (pending)
    M->>O: 试图自己批准 (approve_request)
    O-->>M: 拦截：职责分离，不能自审！
    A->>O: 切换为 approver-1，点击“批准”
    O->>O: 校验角色 + 非本人 + 二次检查订单状态
    O->>O: 执行关闭 + 更新审批单 + 记录前后值审计
    O-->>A: 关闭成功，图表与表格同步刷新
```

### 7.4 动手试一试（完整走一遍审批）

1. 确认右上角是 **`manager-1`**。
2. 在 **Part 3** 点击 **`高价值未关闭 (≥$3k)`**，选中第一笔订单（如 $8,190 的 `30" Monitor`）。
   - 先点 **`Close`**：弹出红色提示，要求先提交审批。
   - 再点 **`申请关闭审批`** → **`提交审批`**：顶部导航条 `Part 4` 的“待审批”变成 **1**。
3. 保持 `manager-1` 不变，进入 **`Part 4 · 审批与治理`**，在审批工作台点 **`批准`**：
   - 即使你临时有审批权限，系统也会提示：**“职责分离拦截 (SoD)：申请人不能审批自己提交的申请”**。
4. 把右上角用户切换为 **`approver-1 · 履约主管`**，再次点击 **`批准`**：
   - 提示“已批准审批单并执行写回”；
   - 回到 **Part 3**，该订单状态已变为 `closed`；
   - 回到 **Part 4** 底部的 **Action 审计日志**，可以看到完整记录：`status: assigned → closed`，并关联了审批单号。

---

## 8. 本体模型变更审批：改表结构也要走评审

在真实企业里，修改生产环境的本体模型（比如给订单加个字段）不能随手改，必须像代码提 PR 一样评审。本 Demo 在 **Part 2** 模拟了这一过程：

1. 在 `Part 2 · 本体建模` 底部的“本体模型变更提案”中填写：
   - 目标对象：`Order`
   - 属性名：`customer_tier`
   - 显示名：`客户等级`
   - 类型：`string`
2. 点击 **`提交模型提案`**，状态变为 `pending`。
3. 如果你用 `manager-1` 点“合并”，会被拦截（作者不能自审）。
4. 把右上角切换为 **`admin-1 · 本体管理员`**，点击 **`合并`**：
   - 本体版本从 `v1` 升级为 **`v2`**；
   - 系统在同一事务里自动给 `obj_order` 表加上 `customer_tier` 列；
   - 现在去 **Agent 接入** 里就能立刻按 `customer_tier` 查询订单了。

---

## 9. 血缘图谱：给每个数字“查户口”

**血缘（Lineage）** 回答三个问题：数据从哪来？经过了什么加工？被谁改过？本 Demo 提供三个层级的血缘：

| 层级 | 在哪里看 | 能回答什么问题 |
|---|---|---|
| **全局/数据集血缘** | 顶部 **`血缘图谱`** | 5 个 CSV → 哪些清洗/Join/Union → 哪些数据集 → 哪 5 类对象 → 被哪些应用/Action 使用 |
| **字段级血缘** | `血缘图谱` 下半部分表格 | `Order.total_amount` 来自 `quantity` 和 `unit_price` 相乘；`assignee_employee_id` 由员工表姓名解析而来 |
| **实例级血缘** | Part 3 选中订单 → 点击 **`查看该订单的端到端血缘与审计`** | 这一笔订单来自公司 A 还是 B 的 CSV？分配到了哪个仓库？谁提交过审批？谁批准过？改前改后分别是什么？ |

---

## 10. Agent 接入：让 AI 在规矩内帮你干活

### 10.1 为什么不让大模型直接写 SQL？

如果让大模型直接连数据库写 SQL，它可能会猜错关联字段、绕过“高价值订单需审批”的规定，甚至误删数据。

本工程采用 **Tool-Governed Agent（工具受治理的智能体）** 模式：**AI 只能调用预先定义好的 8 个工具**，所有查询和修改依然走本体层的安全检查。

```mermaid
sequenceDiagram
    actor U as 用户
    participant L as 大模型（DeepSeek 等）
    participant T as agent.py 统一工具入口
    participant O as 本体层 ontology.py

    U->>L: “帮我查询一下未指派的订单”
    L->>T: 调用 objects_query(assignee is_null)
    T->>O: 白名单校验 + 参数化查询
    O-->>T: 返回 234 笔订单
    T-->>L: 结构化 JSON 结果
    L-->>U: 生成自然语言汇总与表格
    Note over T: 全程记录 agent_tool_log（含耗时与结果）
```

### 10.2 Agent 的 8 个工具（人话版）

| 工具名 | 作用 | 会修改数据吗？ |
|---|---|---|
| `ontology_get_schema` | 查看有哪些对象、字段、关系和动作 | 否 |
| `objects_query` | 按条件查对象，或用共享集合（如 `high_risk_unassigned`） | 否 |
| `objects_get` | 按主键查单个对象 | 否 |
| `links_traverse` | 沿关系双向查询（订单↔客户、员工↔订单等） | 否 |
| `approvals_query` | 查看待审批/已批准/已驳回的申请 | 否 |
| `lineage_query` | 查全局血缘、字段血缘或单个对象血缘 | 否 |
| `audit_query` | 查某个订单的操作审计日志 | 否 |
| `actions_invoke` | 执行转派、关闭、提交审批、批准/驳回、模型提案 | **是（受权限与 Guardrails 约束）** |

### 10.3 动手试一试：和 Agent 连续对话

进入顶部 **`Agent 接入`**，在输入框依次发送（也可以点下方的快捷按钮）：

1. `帮我查询一下未指派的订单` → 右侧 Trace 显示调用了 `objects_query`。
2. `把第一个订单转派给 Alex Rivera` → Agent 记住上文第一个订单，先查详情再调用 `actions_invoke` 完成转派。
3. `这个订单属于哪个客户？` → 自动调用 `links_traverse` 沿 `CustomerOrders` 查找。
4. `当前有哪些待审批申请？` → 调用 `approvals_query`。
5. 把右上角切换为 `viewer-1`，再说 `把第一个订单转派给 Jordan Lee` → 工具返回 `REJECTED`，AI 会如实告诉你权限不足。

### 10.4 配置你自己的大模型（可选）

1. 复制配置模板：
   ```bash
   cp agent.local.example.json output/agent.local.json
   ```
2. 编辑 `output/agent.local.json`，填入你的 SiliconFlow（或其他 OpenAI 兼容服务）的 `api_key`。
   - `output/` 已被 `.gitignore` 忽略，不会上传到 GitHub。
   - 配置每次请求实时读取，保存后无需重启即可生效。
3. 如果 Key 失效或网络断开，系统会自动降级到**本地离线规划器**，并在对话中显示黄色警告，功能不会中断。

---

## 11. 架构图工具怎么选

写文档时，架构图应该和代码一起放在 Git 仓库里维护。常见工具对比：

| 工具 | GitHub 是否直接渲染 | 优点 | 适合场景 |
|---|---|---|---|
| **[Mermaid](https://github.com/mermaid-js/mermaid)** | **是（原生支持）** | 纯文本、零安装、支持流程图/时序图/ER图/状态机 | **本仓库首选**：README 和教程中的所有流程图 |
| **[D2](https://github.com/terrastruct/d2)** | 需导出 SVG/PNG | 自动布局美观，适合复杂系统框图 | 对外汇报、精美架构海报 |
| **[LikeC4](https://github.com/likec4/likec4)** / Structurizr | 需构建站点或导出 | 严格的 C4 分层模型（上下文→容器→组件） | 大型多团队企业级系统 |
| **draw.io / Excalidraw** | 插入图片 | 自由拖拽、手绘风 | 头脑风暴、PPT 配图 |

> **画图心法**（参考 GitHub 上主流 Mermaid Skill 的最佳实践）：
> 1. **一张图只讲一件事**：架构图、时序图、状态机分开画，不要塞成一张蜘蛛网。
> 2. **箭头标上动词**：写清“清洗”“关联”“调用工具”“写回”，而不只是画条线。
> 3. **先总后分**：先用一张全景图建立整体认知，再按模块逐层展开。

---

## 12. 常见问题 FAQ 与名词速查表

### 12.1 常见问题

**Q1：这个 Demo 连的是真实的 Palantir Foundry 吗？**
不是。Foundry 是商业闭源平台。本工程用 Python 标准库 + SQLite + 原生前端，在本地**1:1 模拟了 Foundry 的核心本体概念与工作流**，方便零成本学习和二次开发。

**Q2：我转派/关闭订单后，原始 CSV 会被改掉吗？**
不会。原始 CSV 保持不变；你的修改保存在 `output/foundry_demo.db` 的对象表中。点击右上角 **重置演示数据** 即可恢复初始状态。

**Q3：端口 8000 被占用了怎么办？**
运行 `python run.py --port 8080`，然后访问 `http://127.0.0.1:8080`。

**Q4：怎么把高价值审批的门槛从 $3,000 改成别的数？**
打开 `ontology.py`，修改顶部的 `HIGH_VALUE_THRESHOLD = 3000.0`，重启服务即可。

### 12.2 名词速查表

- **FDE（Forward Deployed Engineer，前置部署工程师）**：深入客户现场，把平台能力快速组合成解决实际业务问题的工程师。
- **Ontology（本体）**：企业中业务对象、属性、关系与操作的统一语义模型。
- **Object Type / Object**：对象类型（模板）/ 对象实例（具体一条数据）。
- **Primary Key / Title**：唯一主键 / 人类可读的显示名。
- **Link Type**：对象之间的关联关系。
- **Object Set**：满足条件的一组对象集合。
- **Action / Guardrail**：受治理的操作 / 操作前必须满足的业务校验。
- **SoD（Separation of Duties，职责分离）**：申请人不能审批自己的申请。
- **Lineage（血缘）**：数据从来源到消费的完整加工与变更链路。
- **Manifest（工具清单）**：告诉 Agent“有哪些工具可用、每个工具需要什么参数”的说明书。
