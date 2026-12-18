# Affiliate Digest Bot

Telegram-бот для отслеживания арбитражных каналов, ИИ-выжимки кейсов и связок, изучения базы терминов и мини-квизов.

## Быстрый запуск локально

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # заполнить TELEGRAM_BOT_TOKEN и LLM_API_KEY
python -m src.main
```

## Деплой 24/7 на Dockhost

1. Залей репозиторий без `.env` и `data/`.
2. В настройках контейнера на Dockhost выбери сборку по `Dockerfile`.
3. Пропиши переменные окружения из `.env.example` в панели Dockhost.
4. Запускай — любой пользователь сможет нажать `/start`, получать ежедневный дайджест и вести своё избранное.
