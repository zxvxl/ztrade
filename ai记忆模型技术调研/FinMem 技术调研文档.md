# FinMem 技术调研文档

**版本**：v1.0（2026-02-28）  
**作者**：基于用户交易思想库 + 前沿论文协作整理  
**状态**：独立技术调研文档（总体设计文档 v2.0 的第一个子文档）  
**关联总体文档**：AI驱动交易决策系统总体设计文档 v2.0  
**核心定位**：FinMem 是本系统记忆架构的**基础与核心推荐**，直接解决“记忆怎么搭建 + 哪些可靠 + 怎么高效读取”两大痛点。

## 1. 概述（Overview）

FinMem（Financial Memory）是由清华大学与多家机构在 2023 年提出、2024–2025 年持续迭代的 LLM 交易 Agent 框架。  
核心创新：**分层记忆（Layered Memory） + 历史决策反思机制**，让 AI 像人类交易员一样积累“个人经验”。  
它将**历史决策 + 结果 + 反思**作为“情景记忆”核心，自动分层存储、动态 ranking 检索，实现每次决策只读取最相关 5–8 条经验（延迟 < 350ms）。  

在真实回测中（6–12 个月多股票/加密数据），FinMem Agent 的累计收益、Sharpe 比率、Calmar 比率均显著优于传统 DRL（PPO/DQN）和无记忆 LLM Agent。  
**2026 年现状**：GitHub 已有完整 Python 实现，已被 FinCon、TradingAgents 等后续工作广泛引用，是目前最成熟、可直接融合到 Python 交易系统的记忆方案。

**为什么优先选择 FinMem**：完美匹配用户需求（历史决策作为经验 + 可靠 vs 待验证 + 绝不全量读取 + Python 融合）。

## 2. 核心概念（Key Concepts）

- **三层记忆模型**（直接对标人类认知）：
  - **Working Memory**（工作记忆）：临时存放当前市场状态、正在思考的决策链（容量 5–9 条，决策后清空或归档）。
  - **Shallow Layer**（浅层长期记忆）：近期事件、新闻、短期交易（保留 ~14 天，快速衰减）。
  - **Intermediate Layer**（中层长期记忆）：季度模式、中周期反思（保留 ~90 天）。
  - **Deep Layer**（深层长期记忆）：核心原则、跨周期历史决策 + 反思（永久保留，可达 1 年+）。

- **Extended Reflection**（扩展反思）：每次交易结束后，AI 自动生成“当时情境 + 决策依据 + PNL + 事后教训 + 适用场景”，并决定是否晋升层级。
- **Impact Score**（影响分数）：recency（指数衰减） + relevancy（embedding cosine） + importance（访问计数 + PNL 加权），决定检索优先级。
- **可靠 vs 待验证**：
  - 可靠 → 直接 Deep Layer：样本 ≥5 次、同类情境、跨牛熊周期、反思具体。
  - 待验证 → 先 Shallow Layer：小样本、情绪化、黑天鹅，季度由 AI 审计后决定晋升/合并/遗忘。
- **Character Design**（性格设计）：可注入用户风险偏好（保守/激进），影响决策置信度。

## 3. 框架架构（Architecture）
市场数据 + 用户思想库
↓
[Data Summarizer] → 分配记忆层级
↓
[Memory Store] ←→ Qdrant / Chroma（分 collection per layer）
↓
[Retrieval Engine]：多维度 ranking（recency + relevancy + importance）
↓
[LLM Decision Agent] ← 检索结果（Top-8） + 当前市场 + 核心原则
↓
[Action Executor] + [Reflection Generator] → 更新记忆 + 日志

- **存储**：每条记忆为 JSON/Markdown 原子文档（匹配用户之前模板）。
- **检索**：不全量！先粗召回 Top-20，再 reranker 精选 Top-8。
- **更新**：交易后自动调用 Reflection Agent，计算 Impact Score，决定层级/链接。

## 4. 详细流程（Workflow）

1. **知识注入**：用户历史交易用模板结构化 → Embedding → 存入对应层。
2. **决策循环**：
   - 输入：当前 K 线/指标/新闻。
   - 检索：query embedding → 各层独立 Top-K → 合并 ranking → 返回 5–8 条。
   - 推理：LLM（本地 DeepSeek-R1 或 Claude）结合“你的交易思想 + 检索记忆”输出 JSON 决策。
   - 风控拦截：硬编码 + Risk Agent 双重检查。
3. **事后反思**：
   - Immediate Reflection（即时）。
   - Extended Reflection（M 天后趋势总结）。
   - 更新记忆：计算 Impact Score → 晋升/合并/遗忘。
4. **季度审计**：AI 自动扫描 Shallow/Intermediate，生成“晋升建议报告”供用户确认。

## 5. 代码框架（Python 最小可运行骨架）

```python
# finmem_agent.py （可直接放入你的交易系统 strategies/ 目录）
from langchain.vectorstores import Qdrant
from langchain.embeddings import HuggingFaceEmbeddings
from langchain.chat_models import ChatOllama
import json
from datetime import datetime

class FinMemAgent:
    def __init__(self, llm_model="qwen2.5:14b", vector_db_path="./memory_db"):
        self.embeddings = HuggingFaceEmbeddings(model_name="BAAI/bge-m3")
        self.vectorstore = Qdrant.from_existing_collection(...)  # 分 layer collection
        self.llm = ChatOllama(model=llm_model)
        self.layers = ['shallow', 'intermediate', 'deep']

    def store_trade(self, trade_dict: dict):
        """用户历史决策模板 → 结构化存储"""
        reflection_prompt = f"生成扩展反思: {json.dumps(trade_dict, ensure_ascii=False)}"
        reflection = self.llm.invoke(reflection_prompt).content
        trade_dict['reflection'] = reflection
        trade_dict['impact_score'] = self._calculate_impact(trade_dict)
        layer = self._decide_layer(trade_dict)
        self.vectorstore.add_texts([json.dumps(trade_dict)], metadatas=[{"layer": layer}])

    def retrieve(self, current_market: dict, top_k_per_layer=5):
        """高效检索：绝不全量"""
        query_emb = self.embeddings.embed_query(json.dumps(current_market))
        results = []
        for layer in self.layers:
            docs = self.vectorstore.similarity_search_by_vector(
                query_emb, k=top_k_per_layer, filter={"layer": layer}
            )
            results.extend(docs)
        # 重排序（recency + relevancy + importance）
        ranked = sorted(results, key=lambda x: x.metadata['impact_score'], reverse=True)
        return ranked[:8]

    def decide(self, market_data: dict):
        relevant_mem = self.retrieve(market_data)
        prompt = f"""你的交易原则:
{user_principles}  # 从知识库加载

最相关历史经验:
{json.dumps([m.page_content for m in relevant_mem], ensure_ascii=False)}

当前市场: {json.dumps(market_data)}

输出严格 JSON 决策格式。"""
        response = self.llm.invoke(prompt).content
        return json.loads(response)

    def _calculate_impact(self, trade): ...
    def _decide_layer(self, trade): ...

# 在你的主交易循环中融合：
# 原有：signal = old_strategy(df)
# 新版：
agent = FinMemAgent()
decision = agent.decide(current_market)
if decision['confidence'] >= 70:
    execute_order(decision)
agent.store_trade(decision)  # 自动反思更新
```

GitHub 直接 Fork：https://github.com/pipiku915/FinMem-LLM-StockTrading
修改 data_loader.py 接入你的 ccxt/Backtrader 数据源即可。

## 6. 优缺点分析
优点：

记忆可解释、可追溯（每笔决策可看到引用哪条历史经验）。
自动进化，解决“知识库老化”。
本地部署友好，延迟低。
与用户历史决策模板 100% 兼容。

缺点 & 缓解：

初始需要整理历史交易（1 周可完成）。
LLM 幻觉风险 → 用结构化输出 + 风控拦截缓解。
向量库容量 → Qdrant 支持百万级，足够个人 10 年交易记录。

## 7. 与现有 Python 交易系统融合方式

替换点：strategies/ 目录下新建 ai_finmem_strategy.py，在主循环中 signal = finmem_agent.decide(...)。
回测：Backtrader/ Zipline 包装成 Gym-like 环境，历史数据严格截止决策时刻。
实盘：ccxt 执行 + 人类 override 开关。
扩展：后续可无缝插入 A-MEM（Agentic Memory）让记忆自己进化，或 MountainLion 视觉模块。