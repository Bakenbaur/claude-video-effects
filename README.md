# 🎬 Claude Video Effects

**Один клип → 17 видеоэффектов. Ноль монтажных программ.**
Скилл для Claude: превращает статичное вертикальное видео (живое или ИИ-аватар HeyGen) в динамичный рилс со счётчиком эффектов и чеклистом, как в вирусных роликах.

![17 эффектов](media/all-effects.png)

▶️ [Посмотреть демо-ролик](media/demo.mp4)

## Эффекты
Vertigo · Locked on · Glitter spotlight · Backdrop word · Digital zoom · The bill · Reject stamp · Giant captions · Dot reveal · Tier list · Red collage · Phone fan · Shortcut rain · Scribble · Moody · Countdown · Pullback (+ Flash cut)

## Как установить (2 минуты)
1. Нажмите зелёную кнопку **Code → Download ZIP** и распакуйте архив.
2. Внутри найдите папку **`claude-video-effects`** и запакуйте её в zip (на Mac: правый клик → «Сжать»).
3. Откройте **Claude** → Настройки → Возможности (Capabilities) → **Skills** → загрузите этот zip.
   *Claude Code:* просто скопируйте папку в `~/.claude/skills/`.
4. Напишите Claude: **«Наложи эффекты на это видео»** и прикрепите ролик 9:16.

Совет: если у аватара зелёный фон, эффект *Backdrop word* поставит огромное слово прямо за вашей спиной.

## Запуск вручную (для тех, кто дружит с терминалом)
```bash
pip install numpy pillow    # и установите ffmpeg
cd claude-video-effects
python scripts/fx.py --list
python scripts/fx.py my_video.mp4 result.mp4 --auto --hd
python scripts/fx.py my_video.mp4 result.mp4 --auto --lang en --tail 10   # английские надписи, последние 10 с без эффектов
python scripts/fx.py my_video.mp4 result.mp4 --plan examples/plan-tier-list.json
```
Все параметры эффектов описаны в [SKILL.md](claude-video-effects/SKILL.md).

---

## English
**One clip → 17 video effects, zero editing apps.** A Claude skill that turns a static vertical talking-head video into a dynamic reel with an effect counter and checklist. Install: download ZIP, zip the `claude-video-effects` folder, upload it in Claude → Settings → Capabilities → Skills, then ask Claude to "add effects to this video". Manual: `python scripts/fx.py in.mp4 out.mp4 --auto --lang en`.

---
Автор: **Бауыржан Жаксыберген** — экономист 10 лет, ИИ для бизнеса, Актобе.
Instagram [@bauyrzhan_zhaksybergen](https://www.instagram.com/bauyrzhan_zhaksybergen/) · Telegram [@BakenbaurZ](https://t.me/BakenbaurZ)

Лицензия MIT — пользуйтесь свободно.
