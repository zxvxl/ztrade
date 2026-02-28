# AI驱动交易决策系统总体设计文档

**版本**：v2.0（2026-02-28）  
**作者**：基于用户交易思想与前沿研究协作整理  
**状态**：总体架构文档（后续将为每项技术生成独立调研文档）

## 1. 背景（Background）

传统量化交易系统高度依赖硬编码规则（如MA交叉、RSI阈值、固定参数）和静态策略，在市场体制（regime）切换、黑天鹅事件或个性化风格变化时极易失效。  
用户核心需求是：**完全抛弃写死策略**，让AI基于**个人交易思想库**（核心原则、模板、案例）和**历史决策+结果+反思**（情景记忆）进行动态决策，实现“AI像我一样思考、像我一样进化”的个性化、自适应交易大脑。  

当前技术成熟度（2026年2月）：LLM Agent + 分层记忆 + RAG/GraphRAG + 多Agent协作 + Agentic Memory 已进入实用阶段。FinMem、FinCon、TradingAgents、A-MEM 等前沿工作在真实回测中显著提升累计收益、Sharpe比率和可解释性，同时支持本地部署与Python无缝融合。  
最终形态：用户现有Python交易系统（ccxt / Backtrader / Zipline 等）的**策略模块**将被完整替换为AI决策模块，支持纸上交易→实盘平滑切换。

## 2. 诉求（Demands / Requirements）

- **知识注入**：AI必须“读取”结构化的交易思想库（原则、历史交易记录），并支持随时增删、自动进化，避免幻觉。
- **记忆管理**：将历史决策（日期、品种、决策依据、PNL、反思、情绪）作为核心经验；区分可靠记忆（大样本、跨周期验证）与待验证记忆（小样本、情绪化）。
- **高效读取**：绝不全量加载；每次决策延迟 < 500ms，仅智能检索最相关5-8条经验（向量+图谱+分层 ranking）。
- **决策输出**：结构化JSON（action、size、SL/TP、confidence、reasoning、引用记忆ID）。
- **系统融合**：无缝替换原有策略模块；支持回测、无未来泄漏、硬编码风控拦截、日志记录、事后自动反思更新记忆。
- **扩展性与隐私**：支持多品种（股票/期货/加密货币）；优先本地LLM（Ollama + Qwen2.5 / DeepSeek-R1）；支持多Agent团队协作。
- **风险控制**：置信度阈值（<70% 不交易）、单笔风险上限、人类override开关。
- **可视化与进化**：支持“看K线图”决策 + 记忆自动合并/遗忘/晋升 + 每周自我基准测试。

## 3. 目标（Goals）

- **短期（1-2周）**：搭建完整知识库 + 最小RAG/FinMem Agent，实现单次决策原型并在Python系统中替换策略模块。
- **中期（1-2月）**：集成多Agent（TradingAgents） + Agentic Memory（A-MEM） + 多模态视觉（MountainLion），跑通完整回测（历史数据严格截止决策时刻）。
- **长期（3-6月）**：系统实现自进化（每笔交易后自动反思 + RL-guided 记忆优化 + 合成数据闭环）；实盘运行；累计收益/Sharpe显著优于原系统，最大回撤可控。
- **量化KPI**：回测Sharpe > 1.8、最大回撤 < -12%、决策可解释性100%、牛熊震荡均有效、每周自动A/B测试选优版本。

## 4. 参考资料（References）

### 核心论文（2023-2026，已验证SOTA）
| 序号 | 论文名称 | arXiv / 会议 | 核心贡献 | GitHub / 代码 |
|------|----------|-------------|----------|--------------|
| 1 | FinMem: A Performance-Enhanced LLM Trading Agent with Layered Memory and Character Design | arXiv:2311.13743 (IEEE Trans. Big Data 2025) | 分层记忆（Working + Shallow/Intermediate/Deep）+ 历史决策反思 | https://github.com/pipiku915/FinMem-LLM-StockTrading |
| 2 | FinCon: A Synthesized LLM Multi-Agent System with Conceptual Verbal Reinforcement | arXiv:2407.06567 (NeurIPS 2024) | 经理-分析师层级 + 概念化信念强化 + 双层风控 | https://github.com/The-FinAI/FinCon（即将开源） |
| 3 | TradingAgents: Multi-Agents LLM Financial Trading Framework | arXiv:2412.20138 (2025) | 真实交易公司模拟（多角色分析师+辩论+风控） | https://github.com/TauricResearch/TradingAgents |
| 4 | A-MEM: Agentic Memory for LLM Agents | arXiv:2502.12110 (NeurIPS 2025) | Agentic Memory：AI自主合并/链接/遗忘/晋升记忆 | https://github.com/agiresearch/A-mem |
| 5 | MountainLion: Multimodal Chart Understanding for Trading Agents | arXiv:2507.20474 (2025) | 多模态视觉（直接“看”K线图识别形态） | - |
| 6 | MIRIX: Six-Layer Memory Architecture for Financial Agents | arXiv:2507.07957 (2025) | Core/Episodic/Semantic/Procedural 等六层记忆 | - |

### 辅助资源
- Awesome-LLM-Quantitative-Trading-Papers（GitHub持续更新）
- GraphRAG金融应用论文集 + LangChain/LangGraph官方示例
- 本地LLM：Ollama + Qwen2-VL-7B（视觉）+ DeepSeek-R1-14B

## 5. 理论基础（Theories）

- **人类认知记忆模型**：FinMem / MIRIX 直接对标 Craik & Lockhart 分层加工理论 + Miller 工作记忆容量（5-9条）+ Ebbinghaus 遗忘曲线（recency/importance 衰减）。
- **Agentic Memory**：A-MEM 提出的“代理式记忆”——记忆不再被动存储，而是由Agent主动决策组织（Zettelkasten + 动态图谱）。
- **RAG / GraphRAG / HybridRAG**：向量检索（cosine）+ 知识图谱关系推理，解决复杂逻辑链（如“同一形态在牛市 vs 熊市”）。
- **多Agent协作理论**：模拟真实交易公司组织结构（经理-分析师层级），通过辩论与信念传播减少幻觉（FinCon / TradingAgents）。
- **反思与自进化**：Extended Reflection + RL-guided 更新（PnL作为reward），实现闭环学习（PilotRAG / Learn to Memorize）。
- **多模态决策**：视觉+文本融合（MountainLion），模拟专业交易员“看图说话”。
- **偏好感知与风险控制**：PAMU（Preference-Aware Memory）用EMA捕捉用户风险偏好；CVaR日内风控 + 概念化信念跨周期强化。
- **Agentic Workflow**：LangGraph 状态机，保证决策可追溯、可中断、可人类干预。

---

**文档使用说明**  
1. 本文档为总体蓝图，后续将为**每一项核心技术**（FinMem、A-MEM、TradingAgents、MountainLion 等）生成独立《调研文档》（含详细概念、框架、流程、伪代码、优缺点、融合点）。  
2. 下一步行动：请指示“生成 FinMem 调研文档” 或 “生成 A-MEM 调研文档” 或 “输出完整代码模板”。  

此文档可直接复制为 `AI_Trading_System_Design_v2.0.md` 使用。  
系统一旦落地，将成为您真正的“数字交易分身”——它会记住每一次决策、自动进化、看图决策、自我优化。  

**准备好进入下一阶段了吗？**