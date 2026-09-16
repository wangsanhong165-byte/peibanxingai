# 音色（Voice Pack）放置规范

本目录 `config/voices/<voice_id>/` 是音色的唯一正确位置。运行时 `VoiceRegistry.resolve(voice_id)` 只认这里，字段与文件名必须一字不差，否则静默回退默认权重（表现为角色声音变成别人的）。

## 目录结构（三个现有音色即标准示例）

config/voices/alims/
  voice.json                 # 元数据（必填）
  Aemeath.wav                # 参考音频（ref 字段指向）
  Aemeath-e15.ckpt           # GPT 权重（gpt 字段指向）
  Aemeath_e8_s272.pth        # SoVITS 权重（vits 字段指向）

config/voices/amiya/  （同构）
config/voices/monika/ （同构）
config/voices/qiong/  （同构，日语声线）

## voice.json 字段

{
  "id": "alims",                    // 与目录名一致，小写
  "name": "Alims",                  // 显示名
  "ref": "Aemeath.wav",             // 参考音频，相对本目录
  "gpt": "Aemeath-e15.ckpt",        // GPT 权重，相对本目录
  "vits": "Aemeath_e8_s272.pth",    // SoVITS 权重，相对本目录
  "prompt_text": "看！雪融爆爆限量款蛋糕……",  // 参考音频的逐字转写，必须与音频内容一致
  "prompt_lang": "zh"               // 转写语言，也决定这个声线"以什么语言发声"：zh/en/ja/ko/yue
}

## 添加新声音的标准流程

**权重有两种放法，现在两种都支持。推荐第一种（引用式）。**

### 方式一：引用引擎资产根（推荐，`qiong` 就是这么做的）

权重放引擎目录，manifest 用 `@engine/` 指过去，**包里不再存权重副本**：

```json
"gpt":  "@engine/GPT-SoVITS-v2pro-20250604-nvidia50/GPT_weights_v2ProPlus/穹妹/qiong2000-20-e30.ckpt",
"vits": "@engine/GPT-SoVITS-v2pro-20250604-nvidia50/SoVITS_weights_v2ProPlus/穹妹/qiong2000-20_e20_s1660.pth"
```

- `@engine/` 展开为 `<仓库>/models/tts/`，后面**照实写引擎目录名**（`GPT-SoVITS-v2pro-…`）与权重目录名
- 优点：**一处权威副本**（每个声线省约 313 MB）；模型目录就是唯一真相
- 代价：包不再自包含——`models/` 挪走或改名，引用它的声线会同时失效（会**明确报错**，不会静默）

### 方式二：把权重放进包内（`alims` / `amiya` / `monika` 是这种做法）

| 位置 | 谁需要它 | 为什么 |
|---|---|---|
| `config/voices/<新id>/` | **app** | 权重与参考音频都在包内，最直接 |
| `models/tts/GPT-SoVITS-…/GPT_weights_<ver>/<名>/` 与 `SoVITS_weights_<ver>/<名>/` | **引擎** | 引擎自己的权重选择器是**扫目录**出来的（`models/…/config.py` 的 `GPT_weight_root` / `SoVITS_weight_root`），要在这里再放一份 |

`<ver>` 由 `.pth` 文件头 2 字节决定：`05` → `v2Pro`，`06` → `v2ProPlus`（自查方法见文末）。GPT 那个目录里还要放一份**参考音频**，与 `Aemeath.wav` / `Amiya_reference.wav` 同处。

### 两种方式的共同点

- **参考音频始终在包内**（`ref` / `refs/`）——引擎不扫参考音频，它由 app 按绝对路径逐次传给引擎
- 路径**只允许指向两个根**：包目录本身、或 `@engine`（`models/tts/`）。指向别处会**明确报错**并说明原因（早先是静默返回空字符串，表现为"声音不对"却查不出）
- 缺失文件同样报错，不再静默回落


### 步骤

1. 建目录：`config/voices/<新id>/`（新id = 小写字母数字下划线）
2. 放入三个文件：
   - 参考音频 `ref.wav`（**3–10 秒**、无背景音乐、口齿清晰的干声）
   - GPT 权重 `xxx.ckpt`
   - SoVITS 权重 `yyy.pth`

   ⚠️ **3–10 秒是服务硬限制，不是建议**：超出范围服务直接返回 HTTP 400
   `参考音频在3~10秒范围外，请更换！`（依据 `docs/tts-emotion-findings.md`）。
   挑素材前先量时长。

   ⚠️ **只按"时长合规"筛素材是不够的**（2026-09-16 实测教训）：参考自身浊音占比过低、或
   素材过短，会把合成输出推向退化（整句读成单个音节）。筛完还要**合成一句 + ASR 回读**验证
   真的读得出来，不能只看指标。
3. 写 `voice.json`（按下面模板，字段文件名必须与实际完全一致）
4. 把权重（以及参考音频）**再放一份**到引擎的 `GPT_weights_<ver>/<名>/` 与 `SoVITS_weights_<ver>/<名>/`
5. 角色卡引用：在 `config/characters/<角色>/character.json` 的 `tts.voice_id` 填新 id
6. 验证：跑
   `python -c "from app.character.voices import VoiceRegistry; from pathlib import Path; print(VoiceRegistry(Path.cwd()).resolve('<新id>'))"`
   确认 gpt/vits/ref 三条路径都 exists=True

### 想要"按情绪换音色参考"（可选，穹妹是唯一有素材的）

`voice.json` 再加一个 `ref_audio` 块，按情绪给参考音频。**这是唯一实测能让 LLM 的 `emotion`
真正改变声音的通道**（`speed_factor` 实测 0/9 指标有效，见 `docs/llm-tts-control-audit.md`）：

```json
"ref": "refs/neutral.wav",
"prompt_text": "这条的原文",
"ref_audio": {
  "pout":  {"ref": "refs/pout.wav",  "prompt_text": "別に私もお腹空いてたから…"},
  "angry": {"ref": "refs/angry.wav", "prompt_text": "引きこもりなめないでよね"}
}
```

- `ref` 仍是**兜底**：情绪没匹配到就用它
- 每条 `prompt_text` 必须与那条参考音频的内容一致
- **单参考的包不写这个块即可**，行为与以前完全一样（优雅降级已实测）
- 情绪键用 `app/runtime/character_intent.EMOTIONS` 里的词；复合情绪 `pout>happy` 按 `pout` 取

## 为什么权重是"两处各一份副本"（2026-09-16 记录，未改）

这两处副本不是谁放错了，是两道限制撞在一起：

1. **app 只能读包内文件**——`app/character/voices.py` 的 `_abs()` 是逃逸防护，manifest 里
   指向包外的路径会**静默返回空字符串**（不报错，表现为"资源缺失"/"声音不对"）
2. **UI 添加声线是"复制进来"**——`VoiceRegistry.add()` 三句 `shutil.copy2`，所以从模型目录
   选完文件，app 会自己拷一份到包内

**能省掉复制、直接引用模型目录**，但需要：放宽 `_abs` 到允许 `models/tts/`、**同时把静默失败
改成明确报错**、`_configured()`/`_descriptor()` 相应调整、四个 manifest 迁移、UI 增加"只引用
不复制"模式。收益是一处权威副本（省约 1.2 GB），代价是**包不再自包含**（`models/` 挪走就全失效）。

**用户 2026-09-16 决定：暂时维持现状，以后再说。** 在此之前不要把它当成"放错了"去"修正"。

> **2026-09-16 晚更新：这条已被上面的「方式一：引用式」取代。** 静默失败已改为明确报错，
> `@engine/` 引用已打通，**`qiong` 已迁移为引用式**（包里不再存权重，省 312.9 MB），真机
> 合成 + ASR 回读验证通过。**alims / amiya / monika 三个仍是"包内副本"形态，尚未迁移**——
> 它们各自只有一对权重，迁移方法同上：把 `gpt`/`vits` 改成 `@engine/…`，然后删掉包内两份文件。

### 参考音频不在这个问题范围内

重复只发生在**权重**上（约 313 MB × 每个声线）。参考音频本来就只有一处功能副本：

| 文件 | 位置 | 性质 |
|---|---|---|
| `refs/`（穹妹 11 条，3.3 MB）| `config/voices/<id>/` | **唯一的功能副本**——app 把它按绝对路径传给引擎 |
| `neutral.wav`（273 KB）| `models/…/<名>/` | **装饰性**——引擎不扫参考音频，只是沿用"权重旁并排放一条参考"的风格 |

所以将来若真做引用式，参考音频有两条路：

- **路一（推荐）**：只有权重走引用，`refs/` 留在包内。权重重复消掉（省 ~1.2 GB），参考不变。
  按归属分开放——权重是引擎真的会扫的资产，参考是 app 的资产。
- **路二**：全搬进 `models/…/<名>/refs/`，包变成零文件的纯清单。最整洁，代价是**引擎目录里出现
  它永远不会读的文件**，且 UI 添加流程必须新增"只引用、不复制"模式。


## 注意事项

- 权重文件较大（ckpt~150MB / pth~130MB），已被 .gitignore 忽略，不提交 git；换机器需手动放回
- 架构匹配：v2Pro 权重（文件头 05）与 v2ProPlus（06）均可被同一服务动态加载（api 按文件头自动识别），无需改 yaml
- `tts_infer.yaml` 的 custom 段只是服务启动默认音色，运行时切角色会通过 /set_gpt_weights + /set_sovits_weights 动态切换，不用手工改 yaml

## 声线语言 ≠ 角色显示语言时会发生什么（2026-09-16）

角色的「回复语言」和声线的 `prompt_lang` 可以是两种语言。此时自动分路：

- 字幕、记忆、对话历史、情绪词表**仍是回复语言**（中文）
- 送给 TTS 引擎的是另一条文本（分句字段 `speech_text`），语言 = 发声语言
- **代价**：模型每轮要写两种语言。实测 A/B（8 轮同一提示词）输出 token 中位 270 → 426，约 **+50%**

解析规则（单一真源：`app/runtime/speech_language.py`）：

```
发声语言 = 角色卡 speech_language      # 显式覆盖；空 = 自动
        │ 声线包 prompt_lang           # 自动：跟随声线
        │ 角色卡 tts.prompt_lang
        └ 回复语言                      # 全缺 → 不分路
```

发声语言 == 回复语言 ⇒ **不分路**，每轮只写一种语言，与改动前逐字节一致。

- 现有 alims / amiya / monika 的语言都与各自角色的 `reply_language` 相同，**不受影响**
- 选了 `qiong`（ja）这类外文声线会自动分路
- 想让外文声线**继续说中文**（旧行为），把角色卡 `speech_language` 显式设为 `zh`
- 排查：`turn_traces` 的 `response.segments[].speech_text` 为空即表示该轮模型没写第二条文本（此时回落为用中文字幕发声）

## 自查音色架构版本（v2Pro / v2ProPlus）

SoVITS 权重的架构版本写在 .pth 文件头前 2 字节（魔数）：

- `05` = v2Pro
- `06` = v2ProPlus

PowerShell 一行命令：

```powershell
$b = [System.IO.File]::ReadAllBytes((Resolve-Path 'config\voices\<音色id>\<权重>.pth'))[0..1]
-join ($b | ForEach-Object { [char]$_ })   # 输出 05 或 06
```

实测（2026-09-03）：
- alims/Aemeath_e8_s272.pth  -> 06 = v2ProPlus
- amiya/Amiya.pth            -> 05 = v2Pro
- monika/Monika_e8_s224.pth  -> 05 = v2Pro

**不需要你操心匹配**：api_v2 在切换音色时会按权重文件头自动识别架构并重建模型（`get_sovits_version_from_path_fast`），三个音色混用 v2Pro/v2ProPlus 在同一服务上没有问题，也无需改 yaml。GPT 侧 .ckpt（s1v3 底模微调）在 v2Pro/v2ProPlus 下通用。
