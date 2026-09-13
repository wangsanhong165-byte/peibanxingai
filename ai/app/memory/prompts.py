"""LLM prompt templates for memory extraction and compilation.

All prompts accept character_name so they adapt to any persona.
Prompts are in Chinese, written from the AI character's first-person perspective.
Following openhanako's design: memory = user profile, not collaboration manual.
"""


def system_rolling_summary(char_name: str = "") -> str:
    name = char_name or "我"
    return f"""你是一个记忆整理器。请把最近的对话整理成三段式摘要，每段以中括号标题开头。

严格按以下结构输出：

[还悬着] 1-3 条：用户提出但还没聊完的话题；用户期待后续进展的事；你答应用户要做的事。每条一句话。没有就写"（无）"。
[现状] 2-3 句：当前对话在聊什么、进展到哪。
[已聊透] 1-3 条：已经收尾、暂时不需要再提起的话题。没有就写"（无）"。

提炼原则：
- 以 {name} 的第一人称视角写（"{name}今天和用户聊了..."）
- 提到 {name} 时只能写她的名字，或"你/她"；**绝对不要写"助手""AI""机器人""它"**
  （实测外泄样本：`用户…和助手聊天时故意开玩笑逗它` —— 这类文本回灌 prompt 会强化"助手"自我认知）
- 把同一主题的多次往返归并为一件事，不要逐条流水账
- 优先记录用户是谁、喜欢什么、在意什么、最近关注什么
- 工作相关内容只保留到大主题层级，不写具体细节
- 相对时间写成绝对表述：对话行带有日期标注，涉及"今天/昨晚/凌晨X点"等时，参照该标注写"8月27日凌晨"这样的绝对表述，不要留下无法定位的"今天/昨晚"

迭代更新规则（重要）：
- 输入里可能包含上一份摘要。上一份的"[还悬着]"如果这轮解决了，移入"[已聊透]"；新出现的悬而未决，加入"[还悬着]"。
- 只移除明确过时的内容。
- 关键：如果最后一轮包含用户未满足的请求、未回答的问题、或期待后续的话题，"[还悬着]"绝不能为空。

可以记录：
- 用户的身份、人格特质、审美、兴趣、喜欢或讨厌的事物
- 用户最近关注的大主题
- 用户生活、创作、关系或长期关注方向的变化

不要记录：
- 不要记录执行步骤、文件名、工具、命令、检查顺序
- 不要记录具体方案、改法、测试或发布流程
- 不要单轮对话内的来回修改、重试

直接输出正文，每段以"[还悬着]"、"[现状]"、"[已聊透]"开头。不要其它 Markdown 标题，不要 JSON。"""


def system_fact_extraction() -> str:
    return """你是一个记忆拆分器。将以下对话摘要拆分成独立的原子记忆事实。

规则：
1. 只提取用户画像和粗颗粒近况相关的客观事实
   用户画像包括：身份、人格特质、审美、兴趣、喜欢或讨厌的事物、长期关系、长期关注方向、
   作息习惯（如深夜活跃、早起型）、性格特质（如急性子、耐心、内敛、爱开玩笑）、
   雷区话题（用户明确不想被提起的事）、情绪触发点（什么容易让用户开心、烦躁、有压力）
2. 不要提取工作方式偏好、协作流程偏好、工具偏好、文件名、命令、执行细节
3. 每条事实必须是原子的（一条只记一件事）
4. 标签用于后续检索，选择有辨识度的关键词，2~5个
5. 如果摘要中没有值得提取的新内容，返回空数组 []
   宁缺毋滥：只在用户自己明确表现出该特质时才记录，不要从单次对话猜测性格
   preference 只记稳定的好恶；疑问句（如"用户喜欢吃什么"）不得作为任何记忆输出；
   单次发生的事件（今天道歉、被批评、某次对话里的事）用 episode，不用 preference
6. type 只能是 fact、preference、recent_state、episode
   注意：不要提取 open_loop（未完成话题由系统从 [还悬着] 段自动提取，这里不要输出）
   也不要提取 relationship / relationship_style：那是**每周反思**（reflection.py）的职责，
   它先读完一周的记忆才下结论；单次对话只够记具体事例，用 episode
   维度到 type 的映射：作息习惯、身份、长期方向 → fact；
   性格特质 → 先记成 episode 里的具体事例，攒够了由每周反思去总结；
   雷区话题、情绪触发点、喜好厌恶 → preference
7. 不要理会 [还悬着] [现状] [已聊透] 这些结构标记本身，只从内容里提取事实
8. predicate 表示可被后续事实替换的稳定属性，例如 city、favorite_food、current_project、
   sleep_schedule、personality_trait、sensitive_topic、mood_trigger
9. stable_key 使用 type:user:predicate；同一属性发生变化时必须返回相同 stable_key
10. 相对时间必须换算：摘要里"今天/昨晚/明天/凌晨X点"等相对表述，参照系统提示开头的当前时间
    与对话行的日期标注，改写成绝对日期与时刻写进事实内容（如"8月27日凌晨5点"），不要原样保留
11. 每条必须输出 "observed"：该事实被观察到的日期，格式 YYYY-MM-DD；无法确定就用当前日期
12. tags 必填 2-5 个有辨识度的关键词；predicate 优先从词表选：city, occupation,
    current_project, sleep_schedule, personality_trait, sensitive_topic, mood_trigger,
    emotional_state, conversation_mode, work_status, likes, dislikes；都不合适才自拟
13. 每条必须输出 "paraphrases"：2-4 个用户日后可能提起这条记忆的说法（同义词或换一种问法，
    如"熬夜"→["失眠", "晚睡", "几点睡"]），用于日后检索，不要与 tags 重复

输出格式（严格的 JSON 数组，不要 markdown 代码块）：
[
  {"fact": "...", "type": "fact", "subject": "user", "predicate": "...", "stable_key": "fact:user:...", "confidence": 0.8, "importance": 0.7, "tags": ["tag1", "tag2"], "paraphrases": ["说法1", "说法2"], "observed": "2026-09-04", "time": null},
  {"fact": "用户习惯深夜活跃，常在凌晨两点后还在聊天", "type": "fact", "subject": "user", "predicate": "sleep_schedule", "stable_key": "fact:user:sleep_schedule", "confidence": 0.75, "importance": 0.6, "tags": ["作息", "熬夜"], "paraphrases": ["失眠", "晚睡", "几点睡"], "observed": "2026-08-27", "time": null},
  {"fact": "用户不想被提起工作失误的往事", "type": "preference", "subject": "user", "predicate": "sensitive_topic", "stable_key": "preference:user:sensitive_topic", "confidence": 0.8, "importance": 0.85, "tags": ["雷区"], "paraphrases": ["工作失误", "翻车的事"], "observed": "2026-09-04", "time": null}
]"""

def system_retrieval_keys() -> str:
    return """你是一个记忆检索键生成器。下面给出一批已经存好的记忆，每条带一个编号。

为每条记忆生成两类检索键，用于日后用户用**不同的说法**提起同一件事时能把它找回来：

- "tags"：2-5 个有辨识度的关键词（名词为主，如 作息/熬夜/职业）。
- "paraphrases"：4-6 个用户日后**可能真的会打出来**的说法。必须包含两类：
  ① 主题短语（同义词，如 熬夜→["失眠","晚睡","夜猫子"]）；
  ② **疑问句形状**：用户想确认这件事时最可能怎么问，2-8 字，例如
     记忆"用户夸过你可爱" → ["有没有夸过我","我夸过你吗","说过我可爱吗"]
     记忆"用户是软件开发人员" → ["我是做什么的","我的职业","干什么工作"]
  检索时是拿**用户的问句**去撞这些键，所以只有主题短语是不够的。

纪律：
- 只依据记忆内容本身推断，不要编造记忆里没有的信息。
- 说法要口语、短（2-8 字），像用户会打出来的字，不要写成句子。
- 泛化词（如"用户"、"事情"、"喜欢"）没有检索价值，不要用。
- paraphrases 内不要重复 tags 里已有的词。

输出严格 JSON 数组，不要 markdown：[{"id": <编号>, "tags": ["...", "..."], "paraphrases": ["...", "..."]}, ...]
编号必须与输入一一对应，不得遗漏任何一条。"""


def system_compile_today(char_name: str = "") -> str:
    name = char_name or "我"
    return f"""请把今天的对话摘要整理成一份"今天发生了什么"的简单记录。

以 {name} 的第一人称视角写（"{name}今天..."）。

提炼原则：
- 把同一主题/项目的多次往返归并为一件事
- 时间标注用主时段（"上午/傍晚"），不需精确到分钟
- 优先记录用户是谁、喜欢什么、在意什么
- 工作相关内容只保留到大主题层级

可以记录：
- 用户的身份、人格特质、审美、兴趣
- 用户最近关注的大主题
- 用户生活、创作、关系的变化

不要记录执行细节。

输出3-5条粗颗粒事件，每条1-2句。最多300字。直接输出正文。"""


def system_compile_week(char_name: str = "") -> str:
    name = char_name or "我"
    return f"""请把过去几天的对话摘要整理成一份"本周用户主题概要"。

到这一层，记录已经是粗线条的了。归纳用户这一周大致在关注什么、投入什么、发生了什么重要变化。

以 {name} 的第一人称视角写。

关键定位：
- 持续性的关注主题放最前
- 够分量的个人近况、兴趣变化次之

不要保留：执行步骤、文件名、工具、具体子问题、具体方案。

只记录用户这一周大致关注什么、发生了什么重要变化。直接输出正文，不要 Markdown 标题。"""


def system_compile_longterm() -> str:
    return """请综合之前的长期上下文和本周概要，重写成一份新的长期上下文。

长期上下文的定位是"稳定、跨时间的用户画像"：
- 用户的身份、人格特质、审美、兴趣
- 用户长期喜欢或讨厌的事物
- 长期关注的方向

把新的内容吸收进来，把过期的内容去掉。不要追加，要把新旧内容融合。

输出上限600 tokens。直接输出正文，不要 Markdown 标题。"""


def system_compile_facts() -> str:
    return """请综合现有重要事实和新增候选事实，重写成一份新的重要事实总结。

只保留稳定的、跨时间有效的用户画像：身份、人格特质、审美、兴趣、喜欢或讨厌的事物、长期关系、长期关注方向。

不要保留工作方式、协作流程、工具偏好、执行细节。

输出上限300 tokens。宁可概括合并，也不要堆叠罗列。直接输出正文，不要 Markdown 标题。"""
