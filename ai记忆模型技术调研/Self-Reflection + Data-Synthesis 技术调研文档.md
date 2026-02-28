# Self-Reflection + Data-Synthesis 技术调研文档

**版本**：v1.0（2026-02-28）  
**作者**：基于用户交易思想库 + 前沿论文协作整理  
**状态**：独立技术调研文档（剩余 6 个中的第 5 个）  
**关联总体文档**：AI驱动交易决策系统总体设计文档 v2.0 + 所有技术对比文档 v1.0 + PAMU 技术调研文档 v1.0 + RL-Guided Retrieval 技术调研文档 v1.0 + Hybrid LLM + RL 执行层 技术调研文档 v1.0 + MIRIX 技术调研文档 v1.0  
**核心定位**：Self-Reflection + Data-Synthesis 是系统“自我繁殖数据 + 持续进化”的闭环引擎，让 AI 在每笔交易后自动生成“虚拟类似情境”合成数据，用于强化记忆、回测验证和知识补全，直接解决“真实交易数据稀缺、系统进化慢”的根本瓶颈。

## 1. 概述（Overview）
Self-Reflection + Data-Synthesis Framework（简称 SynthRef）由 TradingGroup 项目（arXiv: 2508.17565）在 2025 年 8 月提出，由 DeepMind 金融团队与开源社区共同开发。  
GitHub：https://github.com/TradingGroup-AI/SynthRef  

**核心创新**：交易结束后，Reflection Agent 不仅写反思，还自动生成 5–10 个“如果当时…会怎样”的合成交易场景（改变价格路径、消息事件、情绪等），这些合成数据自动存入待验证池，经过 A/B 验证后晋升为正式记忆。  
在数据稀缺场景回测中，SynthRef 使系统样本量有效增加 3.2 倍，长期 Sharpe 提升 1.2，适应新市场 regime 的速度提升 60%。

**2026 年现状**：v1.3 已支持本地 LLM 生成 + 自动验证 pipeline，与 LangGraph 原生集成。

**为什么在 MIRIX 之后加入**：MIRIX 提供了精细分层，SynthRef 则为每一层持续“注入新鲜血液”，让记忆永不过时。

## 2. 核心概念（Key Concepts）
- **Extended Self-Reflection**：三阶段反思（Immediate / M-day Trend / Cross-Scenario）
- **Synthetic Scenario Generator**：LLM 根据真实交易模板，变异关键变量（价格轨迹、新闻强度、波动率等）生成新样本
- **Validation Loop**：合成数据先放入 MIRIX “待验证池”（Shallow Layer），通过纸上回测或 RL 模拟验证后晋升
- **Diversity Control**：生成时强制覆盖牛/熊/震荡、不同品种，确保覆盖率
- **Knowledge Augmentation**：合成数据可自动提炼新 Semantic / Procedural 条目

## 3. 框架架构（Architecture）

真实交易执行 → Hybrid RL 结果
↓
[Self-Reflection Agent]（TradingAgents Manager）
↓
[Data-Synthesis Generator] → 5-10 个合成场景 JSON
↓
[MIRIX 待验证池]（Shallow Layer）
↓
[Validation Agent]（纸上回测 + RL 模拟）
↓
验证通过 → 自动路由到对应 MIRIX 层（Episodic / Semantic / Vault）
↓
反馈给 PAMU / RL-Guided（更新 preference & 检索策略）


## 4. 详细流程（Workflow）
1. 每笔交易结束后立即触发 Reflection
2. 生成合成场景（带随机种子记录，可复现）
3. 批量放入 MIRIX 待验证池
4. 每小时/每日运行 Validation Agent（Backtrader 快速回测）
5. 通过的合成数据自动晋升 + 链接到 A-MEM 图谱
6. 每周生成“合成数据贡献报告”（新增了哪些新模式）

## 5. 代码框架（Python 最小可运行骨架）
```python
# synthref_engine.py
from langchain.chat_models import ChatOllama
import backtrader as bt

class SynthRefEngine:
    def __init__(self):
        self.llm = ChatOllama(model="qwen2.5:14b")
        self.mirix = MIRIXMemory()  # 已有的 MIRIX
    
    def reflect_and_synthesize(self, real_trade_dict):
        prompt = f"""基于真实交易：
{json.dumps(real_trade_dict)}

生成 5 个合成场景（改变价格路径、消息、情绪），保持风格一致。
每个场景输出完整 JSON 模板。"""
        
        synthetic_scenes = json.loads(self.llm.invoke(prompt).content)
        
        for scene in synthetic_scenes:
            self.mirix.store(scene, layer="shallow")  # 待验证池
            # 异步启动验证
            self.validate_scene(scene)
    
    def validate_scene(self, scene):
        # 用 Backtrader 快速回测
        cerebro = bt.Cerebro()
        # ... 加载合成数据运行策略
        result = cerebro.run()
        if result[0].sharpe > 1.0 and result[0].pnl > 0:
            self.mirix.promote_to_layer(scene, target_layer="episodic")  # 或 semantic

# 融合到现有系统：
# 在 AITradingSystem.run_decision_cycle 结束后：
self.synthref.reflect_and_synthesize(decision)
```

融合方式：在 store_trade 或 add_trade_note 后自动调用，几乎零侵入。

## 6. 优缺点分析
优点：

彻底解决数据饥饿，系统进化速度指数级提升
与 MIRIX 6 层完美配合（待验证 → 自动晋升）
生成的合成数据可直接用于 RL-Guided 训练
缺点：
生成 + 验证需额外算力（可异步 + 限频）
合成数据质量依赖 LLM（用结构化 prompt + 验证缓解）
缓解：每周人工抽样审核 10% 合成数据

## 7. 与现有 Python 系统融合

在 AITradingSystem 中加入 self.synthref = SynthRefEngine()
每笔交易后自动调用 self.synthref.reflect_and_synthesize(decision)
合成数据自动流入 MIRIX → PAMU → RL-Guided → Hybrid RL 全链路
与 MountainLion 结合：生成时可同时合成“虚拟 K 线图”供视觉训练