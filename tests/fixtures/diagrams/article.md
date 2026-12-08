## Symptoms

The status indicator on the fictional bench is dark.

```mermaid
flowchart TD
    accTitle: Check a fictional bench
    Check["Inspect the shared status indicator before opening the cabinet · 检查指示灯"] --> Result{"Is the lamp on? · 已亮？"}
    Result -->|Yes| Record["Record the reading · 记录"]
    Result -->|No| Trace["Trace the patch lead · 检查线缆"]
```

## Procedure

```mermaid
flowchart LR
    accTitle: Fictional system architecture
    subgraph Bench
        Panel["Patch panel · 配线架"] --> Switch["Lab switch · 交换机"]
    end
    Switch --> Monitor["Test console · 控制台"]
```

```mermaid
sequenceDiagram
    accTitle: Fictional diagnostic sequence
    participant T as Test console
    participant M as Monitor · 显示器
    T->>M: Request status · 请求状态
    M-->>T: Status received · 状态已收到
```

![Cabinet array and cable route](assets/cabinet.svg){width=70%}

![Fictional input selector](assets/input-selector.png){width=35%}

## Verification

```mermaid
stateDiagram-v2
    accTitle: Fictional state check
    [*] --> Ready
    Ready --> Checked: 检查
    Checked --> [*]
```

```mermaid
erDiagram
    accTitle: Fictional equipment records
    CABINET ||--o{ PANEL : contains
    PANEL ||--o{ PORT : has
```
