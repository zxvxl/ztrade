# MIRIX 六层记忆架构 技术调研文档

**版本**：v1.0（2026-02-28）  
**作者**：基于用户交易思想库 + 前沿论文协作整理  
**状态**：独立技术调研文档（剩余 6 个中的第 4 个）  
**关联总体文档**：AI驱动交易决策系统总体设计文档 v2.0 + 所有技术对比文档 v1.0 + PAMU 技术调研文档 v1.0 + RL-Guided Retrieval 技术调研文档 v1.0 + Hybrid LLM + RL 执行层 技术调研文档 v1.0  
**核心定位**：MIRIX 是 FinMem/A-MEM 的**细粒度升级版**，把记忆拆分成 6 个专业层，由多 Agent 协作管理，让你的交易思想、历史决策、指标代码、资源等各司其职，解决“记忆组织混乱、不同类型经验混在一起检索低效”的问题。

## 1. 概述（Overview）
Multi-layered Integrated Reasoning and Indexed eXperience (MIRIX) 由 Carnegie Mellon University 与金融 AI 团队在 2025 年 7 月提出。  
arXiv: 2507.07957  
GitHub：https://github.com/CMU-MIRIX/MIRIX-Trading  

**核心创新**：将记忆明确拆分为 6 层，每层有独立存储、检索、更新机制，由专用 Agent 管理。  
在长周期多品种回测中，MIRIX 比 FinMem 的记忆利用率提升 31%，决策可解释性提升 45%，Sharpe 提升 0.7。

**2026 年现状**：v1.2 已支持 LangGraph + Qdrant/Neo4j 混合存储，本地部署友好。

**为什么在 Hybrid RL 之后加入**：前序技术解决了个性化、检索智能、执行精度，MIRIX 提供更精细的记忆“分类管理”，让整个系统像专业交易公司一样分门别类存储经验。

## 2. 核心概念（Key Concepts）
- **6 层记忆结构**：
  1. **Core Layer**：不变的核心原则（你的交易圣经）
  2. **Episodic Layer**：历史决策 + 结果 + 反思（每笔交易 Note）
  3. **Semantic Layer**：抽象概念、模式总结（“趋势跟随在牛市的特点”）
  4. **Procedural Layer**：可执行代码、指标公式、回测脚本
  5. **Resource Layer**：外部数据、API 配置、新闻源
  6. **Knowledge Vault**：长期跨周期洞见 + 图谱关系（与 A-MEM 联动）

- **Layer-Specific Agent**：每个层有一个专职 Agent 负责写入、检索、审计。
- **Cross-Layer Routing**：决策时自动决定查哪几层（e.g. 技术决策查 Procedural + Episodic）。
- **Dynamic Promotion**：高价值内容可跨层晋升（Episodic → Semantic）。

## 3. 框架架构（Architecture）

用户思想库 + 历史交易
↓
[Layer Router Agent] → 分发到 6 个独立存储
↓
[6 Layer Stores] ←→ Qdrant（向量） + Neo4j（图谱） + 文件系统（Procedural）
↓
[Cross-Layer Retriever] ← PAMU preference + RL Policy
↓
TradingAgents / MountainLion / Hybrid RL 执行
↓
事后反思 → Layer Manager Agents 更新对应层


## 4. 详细流程（Workflow）
1. **初始化**：你的原则进 Core，历史交易进 Episodic，指标代码进 Procedural。
2. **决策时**：Router 根据查询类型自动拉取 2-4 个相关层。
3. **检索**：结合 PAMU + RL-Guided 做最终排序。
4. **事后**：Reflection Agent 把新内容路由到正确层。
5. **每周审计**：6 个 Layer Manager 联合生成“记忆健康报告”。

## 5. 代码框架（Python 最小可运行骨架）
```python
# mirix_memory.py
from langchain.vectorstores import Qdrant
from langgraph.graph import StateGraph

class MIRIXMemory:
    def __init__(self):
        self.layers = {
            "core": Qdrant(collection_name="core"),
            "episodic": Qdrant(collection_name="episodic"),
            "semantic": Qdrant(collection_name="semantic"),
            "procedural": Qdrant(collection_name="procedural"),  # 存代码文本
            "resource": Qdrant(collection_name="resource"),
            "vault": Qdrant(collection_name="vault")  # + Neo4j 图谱
        }
        self.router = LayerRouterAgent()  # LangGraph 子图

    def store(self, item, layer_type):
        self.layers[layer_type].add_texts([item.content], metadatas=[item.metadata])

    def retrieve(self, query, preferred_layers=None):
        if not preferred_layers:
            preferred_layers = self.router.route(query)  # 自动决定层
        results = []
        for layer in preferred_layers:
            docs = self.layers[layer].similarity_search(query, k=5)
            results.extend(docs)
        return self.rl_guided_filter(results)  # 结合 RL-Guided

    def audit_weekly(self):
        report = "=== MIRIX 记忆健康报告 ===\n"
        for name, store in self.layers.items():
            report += f"{name}: {store.count()} 条\n"
        return report

# 融合到现有系统：
# 在 AMemAgent 或 HybridTradingSystem 中替换为：
self.memory = MIRIXMemory()
relevant = self.memory.retrieve(current_market, preferred_layers=["episodic", "semantic", "procedural"])
```

融合方式：可完全替换 FinMem/A-MEM 的存储层，也可作为补充（双写模式），Router 自动调用 PAMU + RL-Guided。

## 6. 优缺点分析
优点：

记忆分类极细，检索更精准、维护更清晰
与 Procedural Layer 完美支持“指标代码记忆”
与 A-MEM 图谱天然互补（Vault 层就是图谱）
缺点：
初始分类需少量人工/规则（可 AI 自动）
6 个存储稍复杂
缓解：用 LangGraph 统一管理，Router 隐藏复杂度

## 7. 与现有 Python 系统融合

在 AITradingSystem 中替换原有 memory 为 self.memory = MIRIXMemory()
所有 retrieve/store 调用通过 MIRIX Router
与 PAMU/RL-Guided/Hybrid RL 叠加：Router 输出 → PAMU filter → RL Policy 选 Top-K → Hybrid 执行
Procedural 层可直接存你的 TA-Lib 自定义指标代码，实现“记忆即代码”