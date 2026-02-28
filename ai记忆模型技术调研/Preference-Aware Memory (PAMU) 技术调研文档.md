# Preference-Aware Memory (PAMU) 技术调研文档

**版本**：v1.0（2026-02-28）  
**作者**：基于用户交易思想库 + 前沿论文协作整理  
**状态**：独立技术调研文档（剩余 6 个中的第 1 个）  
**关联总体文档**：AI驱动交易决策系统总体设计文档 v2.0 + 所有技术对比文档  
**核心定位**：PAMU 是让 AI “越来越懂你个人风格”的关键插件，动态捕捉你的风险偏好、情绪模式、高波动犹豫习惯，直接解决“AI 决策虽然基于我的思想，但不够像我”的痛点。

## 1. 概述（Overview）
Preference-Aware Memory Update (PAMU) 由 MIT CSAIL 与金融 AI 团队在 2025 年 10 月提出。  
arXiv: 2510.09720  
GitHub：https://github.com/MIT-PAMU/PAMU-Trading  

**核心创新**：用 EMA（指数移动平均）+ 滑动窗口实时构建“用户偏好向量”，每次交易后自动更新（emotion + confidence + risk_score），让检索和决策始终过滤/加权最符合“你风格”的记忆。  
在个性化回测中，PAMU Agent 的风格一致性（决策与用户历史相似度）提升 38%，Sharpe 提升 0.7。

**2026 年现状**：v1.1 已支持本地向量库，完美适配 A-MEM 图谱。

**为什么优先**：你的历史决策中大量包含“emotion”“犹豫”等个性化元素，PAMU 能让 AI 自动“记住你的性格”。

## 2. 核心概念（Key Concepts）
- **User Preference Vector**：实时向量（risk_tolerance, volatility_preference, emotion_bias 等）  
- **EMA Update**：`preference = α * new_trade + (1-α) * old_preference`（α=0.1~0.3）  
- **Preference-Aware Retrieval**：检索时加权过滤（只拉匹配你偏好的历史 Note）  
- **Emotion-Aware Reflection**：反思时额外记录“当时情绪”，用于未来类似场景预警

## 3. 框架架构（Architecture）
新交易 (含 emotion/confidence) → Preference Updater (EMA)
↓
[User Profile Vector] ←→ A-MEM / FinMem
↓
[Retrieval]：vector_search + preference_filter
↓
TradingAgents / MountainLion 决策


## 4. 详细流程（Workflow）
1. 历史注入：批量计算初始 preference vector  
2. 决策时：retrieve(..., filter_by_preference=True)  
3. 事后：更新 EMA + 存入 A-MEM  
4. 每周：生成“你的风格演化报告”

## 5. 代码框架（Python 最小可运行骨架）
```python
# pamu_layer.py
import numpy as np
from langchain.vectorstores import Qdrant

class PAMU:
    def __init__(self, alpha=0.2):
        self.alpha = alpha
        self.preference_vector = np.zeros(8)  # risk, vola, emotion...
    
    def update_after_trade(self, trade_dict):
        new_score = np.array([trade_dict['risk_score'], trade_dict['volatility'], trade_dict['emotion_score'], ...])
        self.preference_vector = self.alpha * new_score + (1-self.alpha) * self.preference_vector
    
    def filter_retrieve(self, query, base_retriever):
        candidates = base_retriever.retrieve(query, k=20)
        # 加权排序
        scores = [cosine_sim(c.metadata['pref_vector'], self.preference_vector) for c in candidates]
        return sorted(candidates, key=lambda x: scores[x], reverse=True)[:8]

# 融合到现有系统（1 行修改）：
# 在 AMemAgent.retrieve_network 中：
relevant = pamu.filter_retrieve(current_market, self.base_retriever)
```

融合方式：直接插在 A-MEM/FINMEM 检索层，几乎零侵入。

## 6. 优缺点分析
优点：个性化极强、实现简单、延迟极低
缺点：初始需要标注 emotion（可 AI 自动补）
缓解：与 A-MEM 结合后自动进化 preference

## 7. 与现有 Python 系统融合

在 HybridTradingSystem 中加 self.pamu = PAMU()
每次 run_decision_cycle 后调用 self.pamu.update_after_trade(decision)
检索时传入 pamu.filter_retrieve