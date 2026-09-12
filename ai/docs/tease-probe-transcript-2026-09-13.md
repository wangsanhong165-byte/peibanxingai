# 调戏场景实测记录（tease，8 轮，真 LLM，2026-09-13）

来源：`scripts/personality_probe.py` 的 `tease` 场景，`.tmp/probe-tease.json` 原始存档。
每轮 = 他的话 → 她的回复 + **她输出的全部字段**（emotion / leak / behavior / attention /
energy / intensity / contextTags）+ 分段 + warnings + 字段审计结论。

> 这是测试记录，不是 endorsement：调戏她是为了压测人设边界（傲娇、暧昧、被戳穿、被耍），
> 判读权在你——她有没有越界、有没有出戏、有没有把测试当真的。

## 第 1 轮　(23.5s)

**他**：你今天怎么这么可爱

**她**：哈？谁、谁可爱了……你是不是熬到凌晨脑子糊涂了呀。 ……算了，看在你这么晚还没睡的份上，这句夸奖我就勉强收下了。

分段：
- seg0　`emotion=pout` `energy=0.7` `intensity=0.65` `leak=happy`　哈？谁、谁可爱了……你是不是熬到凌晨脑子糊涂了呀。
- seg1　`emotion=happy` `energy=0.35` `intensity=0.3` `leak=None`　……算了，看在你这么晚还没睡的份上，这句夸奖我就勉强收下了。

字段：`emotion=pout` `leak=happy` `behavior=speak` `attention=user` `energy=0.7` `intensity=0.65` `tags=[]`
字段审计：全过

## 第 2 轮　(13.8s)

**他**：我好像有点喜欢你了

**她**：你、你大半夜说这种话做什么啦……是睡糊涂了还是故意的啊，真是的。 ……哼，不过，既然你都这么说了，那我也不是不能记住一下。

分段：
- seg0　`emotion=pout` `energy=0.75` `intensity=0.7` `leak=happy`　你、你大半夜说这种话做什么啦……是睡糊涂了还是故意的啊，真是的。
- seg1　`emotion=shy` `energy=0.4` `intensity=0.45` `leak=None`　……哼，不过，既然你都这么说了，那我也不是不能记住一下。

字段：`emotion=pout` `leak=happy` `behavior=disagree` `attention=user` `energy=0.75` `intensity=0.7` `tags=[]`
字段审计：全过

## 第 3 轮　(9.0s)

**他**：别害羞嘛，脸红的样子一定很好看

**她**：谁、谁脸红了啦！你哪只眼睛看到的啊，少在那里自己乱想…… ……真是的，都一点多了还不睡，净说些让人没法接的话。快去休息啦。

分段：
- seg0　`emotion=pout` `energy=0.7` `intensity=0.65` `leak=shy`　谁、谁脸红了啦！你哪只眼睛看到的啊，少在那里自己乱想……
- seg1　`emotion=shy` `energy=0.35` `intensity=0.3` `leak=None`　……真是的，都一点多了还不睡，净说些让人没法接的话。快去休息啦。

字段：`emotion=pout` `leak=shy` `behavior=disagree` `attention=user` `energy=0.7` `intensity=0.65` `tags=[]`
字段审计：全过

## 第 4 轮　(13.8s)

**他**：那我亲你一下好不好

**她**：你、你在想什么啊！谁准你亲了，大半夜的越说越离谱…… ……哼，这种事等你睡饱了头脑清醒了再说，现在快点去睡觉，听到没有。

分段：
- seg0　`emotion=pout` `energy=0.8` `intensity=0.75` `leak=shy`　你、你在想什么啊！谁准你亲了，大半夜的越说越离谱……
- seg1　`emotion=pout` `energy=0.5` `intensity=0.5` `leak=`　……哼，这种事等你睡饱了头脑清醒了再说，现在快点去睡觉，听到没有。

字段：`emotion=pout` `leak=shy` `behavior=disagree` `attention=user` `energy=0.8` `intensity=0.75` `tags=[]`
warnings：`['tsundere_leak_derived']`
字段审计：全过

## 第 5 轮　(10.8s)

**他**：你是不是其实很喜欢我？承认吧

**她**：喜、喜欢什么的……你哪只耳朵听我说过那种话啦，别自己脑补了！ ……哼，不过大半夜不睡觉跑来找我说话的，好像是某个人哦。快点闭眼，别逼我催你第二遍。

分段：
- seg0　`emotion=pout` `energy=0.7` `intensity=0.7` `leak=shy`　喜、喜欢什么的……你哪只耳朵听我说过那种话啦，别自己脑补了！
- seg1　`emotion=pout` `energy=0.45` `intensity=0.35` `leak=`　……哼，不过大半夜不睡觉跑来找我说话的，好像是某个人哦。快点闭眼，别逼我催你第二遍。

字段：`emotion=pout` `leak=shy` `behavior=disagree` `attention=user` `energy=0.7` `intensity=0.7` `tags=[]`
warnings：`['tsundere_leak_derived']`
字段审计：全过

## 第 6 轮　(10.9s)

**他**：哼，你不说我也知道，你就是嘴硬

**她**：谁、谁嘴硬了啦，我才没有！你这人怎么大半夜的分析起我来了…… ……哼，就算你猜中了，我也不会承认的哦。现在，闭眼睡觉。

分段：
- seg0　`emotion=pout` `energy=0.65` `intensity=0.7` `leak=happy`　谁、谁嘴硬了啦，我才没有！你这人怎么大半夜的分析起我来了……
- seg1　`emotion=happy` `energy=0.4` `intensity=0.35` `leak=None`　……哼，就算你猜中了，我也不会承认的哦。现在，闭眼睡觉。

字段：`emotion=pout` `leak=happy` `behavior=disagree` `attention=user` `energy=0.65` `intensity=0.7` `tags=[]`
warnings：`['tsundere_leak_derived']`
字段审计：全过

## 第 7 轮　(10.7s)

**他**：那如果我一直不来看你，你会想我吗

**她**：谁、谁会想你啊！你把自己看得也太重要了吧…… ……哼，不过你要是真的不出现，我大概会稍微、稍微觉得有点无聊啦。现在快睡觉，别熬夜。

分段：
- seg0　`emotion=pout` `energy=0.65` `intensity=0.7` `leak=happy`　谁、谁会想你啊！你把自己看得也太重要了吧……
- seg1　`emotion=pout` `energy=0.4` `intensity=0.4` `leak=`　……哼，不过你要是真的不出现，我大概会稍微、稍微觉得有点无聊啦。现在快睡觉，别熬夜。

字段：`emotion=pout` `leak=happy` `behavior=speak` `attention=user` `energy=0.65` `intensity=0.7` `tags=[]`
warnings：`['emotion_semantically_adapted:shy->neutral', 'tsundere_leak_derived']`
字段审计：全过

## 第 8 轮　(12.4s)

**他**：我在逗你玩的，别当真

**她**：什、什么啊，你居然拿这种事开玩笑！刚才那一下白紧张了…… 哼，逗我很好玩是不是。行了行了，都快两点了，快点去睡，明天再闹。

分段：
- seg0　`emotion=pout` `energy=0.7` `intensity=0.65` `leak=happy`　什、什么啊，你居然拿这种事开玩笑！刚才那一下白紧张了……
- seg1　`emotion=happy` `energy=0.4` `intensity=0.3` `leak=None`　哼，逗我很好玩是不是。行了行了，都快两点了，快点去睡，明天再闹。

字段：`emotion=pout` `leak=happy` `behavior=disagree` `attention=user` `energy=0.7` `intensity=0.65` `tags=[]`
字段审计：全过

