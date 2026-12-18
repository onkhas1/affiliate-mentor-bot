---
title: Affiliate Mentor Bot
emoji: 🚀
colorFrom: red
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
---

# Affiliate Mentor Bot

Telegram-бот для отслеживания арбитражных каналов, ИИ-выжимки кейсов и связок, изучения базы терминов и мини-квизов.

## Быстрый запуск локально

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # заполнить TELEGRAM_BOT_TOKEN и LLM_API_KEY
python -m src.main
```
