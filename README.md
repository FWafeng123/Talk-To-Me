# Talk To Me · Coco

<p align="center">
  <img src="docs/coco-hero.png" width="860" alt="Coco">
</p>

<p align="center">
  <img alt="platform" src="https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-3b6ea5">
  <img alt="python" src="https://img.shields.io/badge/python-3.12-3776ab">
  <img alt="voice" src="https://img.shields.io/badge/voice-Qwen%20realtime-7b5ea7">
  <img alt="brain" src="https://img.shields.io/badge/brain-Ollama%20%7C%20OpenAI--compatible-2f7d5f">
  <img alt="ui" src="https://img.shields.io/badge/ui-pywebview%20%2B%20vanilla%20JS-495057">
</p>

<p align="center"><sub>Windows 桌面 · 千问实时语音 · 可接本地大脑 · 按住就说</sub></p>

一个本地运行的英语口语陪聊桌面应用。Coco 不是客服，也不是批改作业的老师——她/他会先对你的话做出反应，再顺着话题聊下去，允许犹豫、轻笑、自我修正，也会记得你们之前聊过什么。

本次改版重点：**千问实时链路 + 可选本地大脑（Ollama）；设置界面重新梳理；拟人感优先；男版 Coco + 男声；可打包成 exe。**

<p align="center">
  <img src="docs/coco-main.png" width="620" alt="对话界面">
  <img src="docs/coco-voice.png" width="300" alt="声音设置">
</p>

<p align="center"><sub>左：真实对话界面，底部按住说话，波形跟着音量走　·　右：声音与难度，A2 / B1 / C1</sub></p>

**几处不太一样的地方**

- **先反应，再回答。** 会笑、会犹豫、会自己改口，不会一上来就纠正你的语法。
- **听和说是同一条链路。** Qwen 实时音频一口气完成听、想、说，延迟低；想换成本地 Ollama 也行，换个引擎不会换人。
- **花了多少钱看得见。** 本轮 / 今日 / 累计，Thrifty · Balanced · Premium 三档，单价按官方列表价估算。
- **她有记忆。** 每轮都带上下文，隔天回来还记得你上次卡在哪个话题上。

---

## 1. 两条链路，一个 Coco

“听和说”永远交给千问（DashScope），“想”有两种放法。

```
你说话
  ↓
千问 ASR（耳朵）   qwen3-asr-flash
  ↓
文本模型（大脑）   本地 Ollama，或任意 OpenAI 兼容端点
  ↓
千问 TTS（嘴）     cosyvoice-v3-flash
  ↓
你听到 Coco
```

另一条更短：**Qwen one-pass**，千问音频实时模型一次完成“听 + 想 + 说”，只要一把 DashScope Key，延迟最低。

两条链路共用同一套 persona、同一个锁定音色、同一套拟人节奏，换引擎不会换人。

---

## 2. 两条语音链路

| 引擎 | 工作方式 | 需要 | 适合 |
|---|---|---|---|
| **Qwen one-pass**（默认） | 千问 Audio Realtime 一次完成 | DashScope Key | 延迟最低、配置最简单 |
| **Local brain** | 本地 VAD → 千问 ASR → 本地 Ollama / 兼容端点流式 → 逐句千问 TTS | DashScope Key + Ollama（免费） | 最像人、话题延展好、文本成本为零 |

费用由“费用档”统一控制，两个引擎都生效：

| 档位 | 每轮最多 tokens | 记忆轮数 | 实时模型 | 大致感觉 |
|---|---|---|---|---|
| **Thrifty** | 200 | 8 | 3.0 Flash | 最省，短句为主 |
| **Balanced**（默认） | 300 | 12 | 3.0 Flash | 日常陪聊的平衡点 |
| **Premium** | 460 | 18 | 3.1 Realtime Plus | 更长、更细，费用更高 |

另外还有三层省钱机制：静音门控（没说话不请求）、短附和跳过（“嗯/ok”不触发完整回答）、历史轮数限制。正常每天聊 20–30 分钟，费用通常很低；具体以阿里云百炼的实时计费为准。

---

## 3. 安装与运行

### 环境

- Windows 10/11
- Python 3.12（项目自带 `.venv` 即可）
- 麦克风和扬声器

### 源码运行

双击：

```
run_dev.bat
```

或手动：

```bat
.venv\Scripts\python.exe desktop_app.py
```

### 首次配置

打开右上角 **Settings**，只需要看四块：

1. **Coco**：选 she / he；选一个小头像；填你的名字。
2. **Voice**：选引擎。默认 **Qwen one-pass**；想更有人味、文本成本为零，选 **Local brain**。
3. **Keys & cost**：填 DashScope Key，选费用档。
   - **Ollama endpoint**（可选）：`http://127.0.0.1:11434`，留空则由千问兼任大脑
   - **DashScope Key**：阿里云百炼 `bailian.console.aliyun.com` → API Key
   - 已保存的 Key 不会回显；留空表示保留，点 `remove` 才会删除。
4. **Advanced**（默认折叠）：模型、自然停顿、软打断、静音门控、跳过短附和。

点底部 **Save** 才生效。之前是“点一下头像立刻保存”，现在改成一次性提交，避免设置页里来回切引擎导致的混乱。

> 只有一把 DashScope Key 也能用：保持在 Qwen one-pass 即可。  
> 缺 DashScope Key 时应用会提示并自动打开设置；Local brain 还要一个能跑的 Ollama。

---

## 4. 拟人是怎么做的

不是只改一句 system prompt，而是四层一起：

1. **人设层**：Coco 明确“不是助手/老师/客服”，先反应再回答；8–30 词；允许 `Hmm`、`Wait`、`Actually`、轻笑、自我修正；不宣告情绪、不总结、不列点；被打断不道歉，直接接住。
2. **节奏层**：文本模型流式输出按句切分；第一句前有 0.34–0.82 秒“思考停顿”；句间 0.10–0.20 秒呼吸；不是整段合成完才播。
3. **打断层**：你开口时清空 TTS 队列、flush 音频、立即停播；被打断的半句会保留在上下文里，Coco 知道刚才说到哪。
4. **口音层**：每个会话锁定一个音色，成功一次就写回设置，之后不再换。女声 `loongeva_v3.6`、男声 `loongjohn`，都是原生英文美音；不再出现“上一句英音、下一句中文口音”的跳变。云端全失败时才回落到 Windows SAPI 同性别音色，仍然不换性别。

千问 TTS 的英文原生音色不接受 `instruction` 参数，所以代码对 `loong*` 音色走“无 instruction”分支，避免为了加情绪而回退到另一个中文口音音色。

---

## 5. Coco 的外观

女版保留 3 个经典：

| 设置里的名字 | 文件 | 感觉 |
|---|---|---|
| **Classic** | `assets/coco.png` | 原版半写实 2D，最熟悉的 Coco |
| **Mentor** | `assets/coco_scholar.png` | 眼镜、书卷气，像一个耐心的对话伙伴 |
| **Cozy** | `assets/coco_cozy.png` | 暖色、居家，适合晚上放松聊 |

男版 2 个：

| 设置里的名字 | 文件 | 感觉 |
|---|---|---|
| **Classic** | `assets/coco_male_classic.png` | 奶白卫衣、3D 卡通，轻松、年轻 |
| **Mentor** | `assets/coco_male_mentor.png` | 墨绿开衫、圆框眼镜、书房暖光，沉稳 |

设置里只显示 78px 的小头像卡，不再用大图占满一屏；主界面顶部也只保留一个小圆头像。旧的 creative / outdoor / evening 文件还在 `assets` 里，但界面不再展示，避免“头像太多、选择困难”。

---

## 6. 打包成 exe

双击：

```
build_exe.bat
```

它会：

1. 安装 `requirements.txt`
2. 确认 PyInstaller
3. 用 `Talk_To_Me.spec` 打包
4. 检查 `dist\Talk_To_Me\Talk_To_Me.exe`

第一次大约 3–8 分钟。完成后双击：

```
dist\Talk_To_Me\Talk_To_Me.exe
```

**注意：整个 `dist\Talk_To_Me` 文件夹要一起移动，不能只拿 exe。** 依赖、`app_ui`、`assets` 都在 `_internal` 里。

`Talk_To_Me.spec` 里已经加了 `collect_all("dashscope")`。这一步很关键：`dashscope` 是在 `voice_core.py` 里延迟导入的，普通 PyInstaller 扫描不到；漏了它，exe 能打开、能聊天，但语音会静默失效。

构建时出现的 `webview.platforms.android`、`pycparser.lextab/yacctab`、`tzdata` 警告在 Windows 下无害，可以忽略。

---

## 7. 数据与隐私

全部在本机：

```
%LOCALAPPDATA%\TalkToMe\
  settings.json          # Key、外观、费用档
  coco_memory.db         # 对话记忆、生词、复习
  Conversations\         # 会话存档 Markdown
```

- Key 只存在本机 `settings.json`，不上传到任何第三方服务器。
- 语音会发给你配置的千问接口，这是云端语音和云端大脑的必要条件。
- 卸载/重置：关闭应用，删除 `%LOCALAPPDATA%\TalkToMe` 即可；源码和 exe 不受影响。

---

## 8. 常见问题

**打开后提示 “Add a DashScope key — Qwen listens and speaks”**  
去设置里填入 DashScope Key；想用本地大脑，把引擎切到 Local brain 并填好 Ollama 地址。

**有文字、没声音**  
先点 Settings 里的 `Test the voice`。如果试听正常，检查麦克风/扬声器设备；如果试听也失败，检查 DashScope Key 是否开通了 `qwen-audio-3.0-tts-flash` 的权限。打包版还要确认 `_internal\dashscope` 存在（本 spec 已处理）。

**界面被放大、右边的生词栏和底部 Talk 按钮看不到**  
已修复。原因：窗口按物理像素开 1420×860，而这台机器是 2880×1800 / 200% 缩放，网页按 CSS 像素布局，只剩约 710×430 可见。现在启动时按系统 DPI 换算窗口尺寸，放不下就自动最大化；同时补了 980 / 760 两个窄屏断点。若还看到旧样子，说明你开的是 `dist\Talk_To_Me_old` 里的旧 exe。

**打字的时候麦克风被打开了**  
已修复。现在打字只开扬声器（扬声器播 Coco 的回复），麦克风保持关闭；之后点 Talk 才会升级成真正的语音通话。

**声音口音变了 / 一会男一会女**  
正常情况下每个会话锁定一个音色。若在设置里切了 she/he，会清空旧音色并重新锁定，这是预期行为。不要在会话中途改性别。

**exe 启动后闪退**  
用 `run_dev.bat` 先在源码模式复现；多数是杀毒软件拦截 PyInstaller 解包，或 `dist\Talk_To_Me` 被拆开移动。把整个文件夹加入白名单再试。

**费用比预期高**  
切到 Thrifty；打开 Skip silence / Skip backchannels；Advanced 里把记忆轮数调小。Premium 的 3.1 Realtime Plus 单价更高，日常陪聊用 Balanced 就够。

---

## 9. 文件地图

```
Talk_To_Me.adv/
  desktop_app.py        # pywebview 窗口 + Api 桥 + 设置
  voice_core.py         # 双引擎、VAD、ASR、TTS、拟人节奏、打断
  llm_client.py         # OpenAI 兼容文本客户端（DashScope / Ollama）
  memory_store.py       # SQLite 记忆、生词、复习
  live_words.py         # 生词卡、释义、IPA
  app_ui/index.html     # 单文件界面（四分区设置）
  assets/               # 头像与缩略图
  Talk_To_Me.spec       # PyInstaller 配方（含 dashscope）
  build_exe.bat         # 一键打包
  run_dev.bat           # 源码运行
  requirements.txt
```

---

## 10. 已验证 / 未验证

已验证：

- `py_compile`：`llm_client.py`、`memory_store.py`、`voice_core.py`、`desktop_app.py`、`live_words.py`
- `_selftest.py`：设置读写、费用档、人设、音色候选、`Memory.pairs`、provider 路由
- 千问 TTS 男女音色实际合成：女 `loongeva_v3.6`（166,956 bytes PCM）、男 `loongjohn`（217,044 bytes PCM）
- 打包后的 exe 能启动，`_internal\dashscope` 已包含

未验证（需要你的真实麦克风和 Key 才能做）：

- 完整麦克风链路“说话 → VAD → ASR → 文本模型 → TTS”的端到端延迟
- Qwen one-pass 的端到端对话

这些不影响代码交付，但第一次使用时建议先用 `Test the voice`，再开一次短会话确认麦克风权限。

---

## 11. 2026-12-05 收尾修复

这一轮只做“能用”，不再堆功能：

1. **窗口尺寸按 DPI 换算**（`desktop_app.py::_window_geometry`）。之前 exe 带 `dpiAware` 清单，在 200% 缩放下 1420×860 物理像素只等于 710×430 CSS 像素，界面右侧和底部按钮全被裁掉。现在按 `GetDpiForSystem()` 放大窗口，超屏则自动最大化。
2. **窄屏断点**（`app_ui/index.html`）。1180 → 980 → 760 三档，依次收起生词栏、缩小左侧人物栏、单列显示，任何尺寸下 Talk 按钮都在视野内。
3. **打字不再开麦**（`voice_core.py::_start_text_session`）。原先 `send_text` 直接调 `start()`，会打开麦克风并跑整套监听。现在打字只开扬声器；点 Talk 时 `start()` 会先收掉打字会话再开麦。
4. **外观名与设置对齐**。界面里的 Cozy / Mentor 之前被 `LOOK_ALIASES` 折算成 Classic，选了等于没选；现在 `scholar` / `cozy` 是一等公民，旧值 `mentor` / `storybook` 仍可兼容。
5. **补回丢失文件**：`llm_client.py`（按原 API 重写，含 `chat / chat_stream / json_chat / provider`，并把 `api：sk-…` 这类粘贴残留清洗掉）、`assets/`、`requirements.txt`、`run_dev.bat`、`build_exe.bat`。
6. **Coco 不再被裁切**：左栏改成「人像区 + 音频区」两段式，人像用 `object-fit: contain` 完整显示，不再被 280px 宽的面板切成半张脸。
7. **新增科幻音频律动**（`#vizCanvas`）：Coco 说话时按 TTS 实际音量跳动，你说话时切到 `MIC · LIVE` 并跟随麦克风电平；空闲时是缓慢呼吸的波形。电平由 `voice_core._emit_level()` 以约 14Hz 推给界面，前端用 `requestAnimationFrame` 平滑。

本轮实测（源码模式、真实 Key）：

- `chat()` 0.5s 返回 `Pong! 🏓`；`chat_stream()` 首 token 0.47s
- 千问 TTS 连续三次 0.6–2.1s，长度 87k–100k PCM，无回落
- 打字一问一答：回复正常生成，`mic=None`（麦克风未打开），扬声器已开
- 点 Talk 后：`run=True, text_only=False, mic=True`，状态回到 Ready
- 打包版 exe 启动、窗口几何、界面截图均已复核

## 12. 2026-12-05 最终收尾（本轮）

- **人像不再被切**：左栏改为「绝对铺满 + 118% 宽度顶对齐 + 底部多段渐变羽化」，1024x1536 的立绘整张都在，脸不再被裁；设置里的三张脸型缩略图改为 aspect-ratio:1/1，整张脸完整显示（此前固定 64px 高度只截到眼睛一条）。
- **人像与音频融为一体**：音场改成取自立绘的暖棕（#1b110e / #2a1a15 / #4a322a），波形用香槟-蜜桃渐变（#fff3e7 → #ffc0a2，麦克风侧 #ffd9a6），基线落在 66% 高度、最大振幅 36%，并在底部加了一层同色暖光晕，视觉上是「声音从她身上长出来」，不再是两块硬拼。
- **右侧/设置简化**：Learning 的 5 个方框按钮合成一条胶囊；设置抽屉压成 3 块（Coco 形象 / Voice / 你的名字）+ 两个默认折叠项（API keys、More settings）。
- **打字 bug（真 bug）**：qwen 模式下第二次以后打字会被塞进 _typed_pending 而不是走文本管线，表现为「发出去没反应」。现在 text_only 会话里的输入一律回到 pipe_q，实测连续三轮都有回复且麦克风全程关闭。
- **识别灵敏度**：本地门控阈值 560/420 → 820/700，且叠加自适应底噪（ambient*1.8）；起说需连续 3 帧（≈0.6s），断句需静音 0.95s 且有声 0.55s；qwen 实时链路也强制走本地门控（不再把开麦音频整段推给服务端），barge-in 需连续 5 帧且 peak > max(2000, 2.2×阈值)，并加 0.35s 冷却；新增 _noise_transcript 过滤 "thank you/嗯" 这类短幻听。
- **本轮 exe 已重打包**：dist\Talk_To_Me\Talk_To_Me.exe（含以上全部改动），桌面快捷方式指向它。
## 13. 2026-12-05 听音层重做（不是修补）

**问题定性（有数据）**：本机麦克风阵列在安静房间的底噪是 peak=1（16k/16bit），扬声器放音时麦克风峰值也只有 200~2100。旧版用固定门槛 820 判定"有人在说话"，等于把正常说话整段过滤掉——所以"打字很快、说话没反应"。另外旧版每帧 200ms，起说还要连续 3 帧（0.6s），短句根本进不来。

**新设计**
1. **帧长 200ms → 32ms**（CH 3200→512），起说只要连续 3 帧≈96ms，断句静音 0.60s，最长一段 20s，前置预录 0.4s。
2. **门槛改为跟随房间**：Gate 用最小值跟踪器估计底噪，阈值 = max(70, 底噪×灵敏度系数)，灵敏度 High=2.5 / Normal=4 / Low=7（设置里可选，默认 High）。不再有 820 这种绝对数。
3. **回声自听修复**：她说话时麦克风会收到自己的声音。旧代码仍走"起说判定"，导致她一说就被自己打断（日志里 Talking… 紧接着 Hearing you…）。现在 self._speaking 期间**完全不做起说判定**，只允许 peak>max(4×阈值, 4000) 且持续 6 帧的强打断。
4. **中文串音过滤**：房间里的电视/别人说中文会被 ASR 成整段中文并劫持对话（实测抓到"哦，就去教语文。""买科比就记住一句话…"）。作为英语口语练习，CJK 占比 > 50% 的转写直接丢弃（静默，不打扰）。
5. **不再"静默失败"**：ASR 空结果 → 状态栏 Didn't catch that · say it once more；被判定为噪声 → 静默回 Ready。
6. **麦克风自检**：设置 → Voice → ◎ Test mic，录 4s 并回显设备名 / peak / 中位电平 / 识别到的文字。peak<120 就是 Windows 麦克风权限或耳机问题，不是 App 问题。
7. **逐事件日志**：%LOCALAPPDATA%\TalkToMe\logs\voice.log 记录每段的时长、峰值、门槛、ASR 原文与丢弃原因。

**链路验证（无人工）**
- 干净英文 wav → ASR：'Hey Coco, do you actually like rainy days or do you just say that?'（4.7s）
- 连续三轮打字：均有回复、麦克风全程关闭
- 播放语音模拟说话：能触发 Hearing you… 并走完 ASR→回复→TTS；她说话期间不再被自己的声音打断

**默认引擎改为 Qwen one-pass**（延迟最低、只吃一把 Key）；本地大脑（Ollama）仍可在设置里切回，能逐句控制语气和停顿，代价是多一次往返。


---

## 许可、免责与致谢

- **代码**：MIT 许可，见 [LICENSE](LICENSE)。
- **内置字体**：Nunito，SIL Open Font License 1.1，见 [assets/fonts/OFL.txt](assets/fonts/OFL.txt)。
- **非官方项目**：与阿里云、通义千问（Qwen）、DashScope 没有隶属或背书关系，相关名称与商标归各自所有者。
- **Coco 是 AI 生成的形象**，不是真人，也不指向任何可识别的具体个人。
- **自备 Key**：仓库不含任何 API Key。请填自己的 DashScope Key，也不要把 Key 提交回仓库。
- **仅供个人学习与实验**。若把它用于向公众提供服务，请自行确保符合所在地法律与平台条款（在中国大陆，涉及《生成式人工智能服务管理暂行办法》及深度合成相关规定）。