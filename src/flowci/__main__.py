"""FlowCI Web, приём событий и опциональный Telegram-бот."""

from __future__ import annotations

import asyncio
import logging
import signal
from contextlib import suppress

from flowci.agent import TaskAgent
from flowci.bookstack import BookStack
from flowci.config import load_settings
from flowci.ingest import start_ingest
from flowci.llm import RouterAI
from flowci.schedule import ReminderScheduler
from flowci.store import Store
from flowci.vikunja import VikunjaClient
from flowci.webui import FlowCIWeb


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        asyncio.run(_async_main())
    except KeyboardInterrupt:
        return


async def _async_main() -> None:
    settings = load_settings()
    log = logging.getLogger("flowci")
    log.info("starting %s", settings.public_dict())
    try:
        bookstack = BookStack.from_settings(settings) if settings.flowci_web_password else None
    except ValueError as exc:
        log.warning("BookStack отключён. %s", exc)
        bookstack = None
    store = Store(settings.db_path)
    vikunja = VikunjaClient(settings)
    llm = RouterAI(settings)
    agent = TaskAgent(settings, store, vikunja, llm)
    bot = dispatcher = None
    if settings.tg_bot_token:
        from flowci.telegram import build_bot, build_dispatcher

        bot = build_bot(settings)
        dispatcher = build_dispatcher(settings, store, agent)
    ui = FlowCIWeb(settings, vikunja, store, bookstack) if settings.flowci_web_password else None

    async def send(text: str) -> int | bool | None:
        assert bot is not None
        chats = store.delivery_chats(settings.tg_allowed_user_ids)
        if not chats:
            log.info("delivery skipped: no owner")
            return None
        message_id: int | None = None
        for chat_id in chats:
            message = await bot.send_message(chat_id, text[:4000])
            message_id = int(message.message_id)
        if len(chats) == 1 and message_id is not None:
            return message_id
        return True

    delivery = send if bot is not None else None
    agent.outbox_sender = delivery
    scheduler = ReminderScheduler(settings, store, agent, delivery)
    runner = None
    try:
        runner = await start_ingest(agent, settings, configure_ui=ui.register if ui is not None else None)
        scheduler.start()
        if dispatcher is None:
            await _wait_for_shutdown()
        else:
            await dispatcher.start_polling(bot, allowed_updates=["message", "callback_query"])
    finally:
        scheduler.shutdown()
        if runner is not None:
            await runner.cleanup()
        await vikunja.aclose()
        await llm.aclose()
        if bookstack is not None:
            await bookstack.aclose()
        if bot is not None:
            await bot.session.close()
        store.close()


async def _wait_for_shutdown() -> None:
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    with suppress(NotImplementedError):
        loop.add_signal_handler(signal.SIGTERM, stopped.set)
    try:
        await stopped.wait()
    finally:
        with suppress(NotImplementedError):
            loop.remove_signal_handler(signal.SIGTERM)


if __name__ == "__main__":
    main()
