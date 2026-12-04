# deleted_messages.py
# -*- coding: utf-8 -*-

__id__ = "deleted_messages"
__name__ = "Deleted & Edited Messages"
__description__ = "Кеш удалённых и изменённых сообщений, дневной лимит, BottomSheet, Bulletins"
__author__ = "Rel1ksProger"
__version__ = "1.0.0"
__app_version__ = ">=13.1.1"
__sdk_version__ = ">=1.4.4.3"
__category__ = "chats"

import time
import datetime

from base_plugin import BasePlugin, HookResult, HookStrategy
from ui.bulletin import BulletinHelper
from ui.settings import Header, Switch, Input, Text, Divider
from org.telegram.ui.ActionBar import BottomSheet, Theme
from org.telegram.messenger import AndroidUtilities
from android.widget import LinearLayout, TextView

# ----------------------------- хранилище -----------------------------
_cache = {}          # dialog_id -> list[dict]  (удалённые и изменённые)
_daily_stats = {}    # dialog_id -> {"date": "YYYY-MM-DD", "count": int}
_max_daily_limit = 1000  # Жёсткий потолок (10-1000)


def _get_today_str():
    return datetime.datetime.now().strftime("%Y-%m-%d")


def _check_and_reset_daily(dialog_id):
    """Сбрасывает счётчик, если наступил новый день."""
    today = _get_today_str()
    stats = _daily_stats.get(dialog_id)
    if stats is None or stats["date"] != today:
        _daily_stats[dialog_id] = {"date": today, "count": 0}
    return _daily_stats[dialog_id]


def _add_to_cache(dialog_id, record, event_type="deleted"):
    """Добавляет запись с учётом дневного лимита."""
    stats = _check_and_reset_daily(dialog_id)
    if stats["count"] >= _max_daily_limit:
        return False
    stats["count"] += 1

    record["event"] = event_type  # "deleted" или "edited"
    lst = _cache.setdefault(dialog_id, [])
    lst.insert(0, record)
    while len(lst) > 500:  # Ограничение размера для BottomSheet
        lst.pop()
    return True


def _determine_media_type(msg):
    if getattr(msg, "isSticker", False): return "STICKER"
    if getattr(msg, "isPhoto", False): return "PHOTO"
    if getattr(msg, "isVideo", False): return "VIDEO"
    if getattr(msg, "isVoice", False) or getattr(msg, "isMusic", False): return "AUDIO"
    if getattr(msg, "isDocument", False): return "DOCUMENT"
    if getattr(msg, "messageText", None): return "TEXT"
    return "OTHER"


class DeletedMessagesPlugin(BasePlugin):
    def on_plugin_load(self):
        self.logger.info("DeletedMessages loaded")
        # Регистрируем хук на обновления Telegram (удаление + редактирование)
        self.add_hook("TL_updateDeleteMessages")
        self.add_hook("TL_updateDeleteChannelMessages")
        self.add_hook("TL_updateEditMessage")
        self.add_hook("TL_updateEditChannelMessage")

    # -------- обработчик обновлений --------
    def on_update_hook(self, update_name, account, update) -> HookResult:
        try:
            if update_name in ("TL_updateDeleteMessages", "TL_updateDeleteChannelMessages"):
                self._handle_delete(update, account)
            elif update_name in ("TL_updateEditMessage", "TL_updateEditChannelMessage"):
                self._handle_edit(update, account)
        except Exception:
            self.logger.exception("DeletedMessages hook error")
        return HookResult()  # не вмешиваемся в обработку

    def _handle_delete(self, update, account):
        """Извлекает сообщения из апдейта удаления."""
        messages = getattr(update, "messages", None) or getattr(update, "message", None)
        if not messages:
            return
        if not isinstance(messages, (list, tuple)):
            messages = [messages]

        # Определяем dialog_id (из первого сообщения или channel_id)
        dialog_id = None
        for msg in messages:
            if hasattr(msg, "dialog_id"):
                dialog_id = msg.dialog_id
                break
        if dialog_id is None:
            channel_id = getattr(update, "channel_id", None)
            if channel_id:
                dialog_id = int(str(channel_id).replace("-100", "-"))
        if dialog_id is None:
            return

        for msg in messages:
            record = {
                "sender": self._get_sender_name(msg, account),
                "time": time.time(),
                "media": _determine_media_type(msg),
                "preview": (getattr(msg, "message", "") or "")[:100],
                "msg_id": getattr(msg, "id", 0),
            }
            if _add_to_cache(dialog_id, record, "deleted"):
                if self.get_setting("show_toast", True):
                    BulletinHelper.show_info(f"Удалено: {record['sender']} · {record['media']}")
            else:
                BulletinHelper.show_error("Дневной лимит исчерпан")
                break

    def _handle_edit(self, update, account):
        """Извлекает сообщение из апдейта редактирования."""
        message = getattr(update, "message", None)
        if not message:
            return
        dialog_id = getattr(message, "dialog_id", None)
        if dialog_id is None:
            return

        record = {
            "sender": self._get_sender_name(message, account),
            "time": time.time(),
            "media": _determine_media_type(message),
            "preview": (getattr(message, "message", "") or "")[:100],
            "msg_id": getattr(message, "id", 0),
        }
        if _add_to_cache(dialog_id, record, "edited"):
            if self.get_setting("show_toast", True):
                BulletinHelper.show_info(f"Изменено: {record['sender']} · {record['media']}")
        else:
            BulletinHelper.show_error("Дневной лимит исчерпан")

    def _get_sender_name(self, msg, account):
        """Пытается получить имя отправителя."""
        try:
            from client_utils import get_messages_controller
            controller = get_messages_controller(account)
            sender_id = getattr(msg, "sender_id", None)
            if sender_id and controller:
                user = controller.getUser(sender_id)
                if user:
                    return user.first_name or user.username or str(sender_id)
        except Exception:
            pass
        return "Неизвестный"

    # -------- BottomSheet --------
    def create_menu_items(self):
        return [{"text": "Удалённые и изменённые", "onClick": self._open_bottom_sheet}]

    def _open_bottom_sheet(self, fragment):
        dialog_id = self._current_dialog_id(fragment)
        if dialog_id is None:
            self.logger.warning("Не удалось определить ID диалога")
            return
        records = _cache.get(dialog_id, [])
        stats = _check_and_reset_daily(dialog_id)
        self._build_bottom_sheet(fragment, dialog_id, records, stats)

    def _current_dialog_id(self, fragment):
        try:
            return fragment.getDialogId()
        except Exception:
            return None

    def _build_bottom_sheet(self, fragment, dialog_id, records, stats):
        ctx = fragment.getParentActivity()
        if not ctx:
            return

        sheet = BottomSheet(ctx, False, fragment.getResourceProvider())
        sheet.setApplyBottomPadding(False)
        sheet.setApplyTopPadding(False)

        container = LinearLayout(ctx)
        container.setOrientation(LinearLayout.VERTICAL)
        pad = AndroidUtilities.dp(16)
        container.setPadding(pad, pad, pad, pad)

        title = TextView(ctx)
        title.setText(f"Удалённые/изменённые за сегодня ({stats['count']}/{_max_daily_limit})")
        title.setTextSize(18)
        container.addView(title)

        clear_btn = TextView(ctx)
        clear_btn.setText("🗑 Очистить кеш этого чата")
        clear_btn.setTextColor(0xFFE53935)
        clear_btn.setOnClickListener(lambda v: (self._clear_chat(dialog_id), sheet.dismiss()))
        container.addView(clear_btn)

        if not records:
            empty = TextView(ctx)
            empty.setText("Нет записей")
            container.addView(empty)
        else:
            for rec in records:
                container.addView(self._record_view(ctx, dialog_id, rec, sheet))

        sheet.setCustomView(container)
        sheet.show()

    def _record_view(self, ctx, dialog_id, rec, sheet):
        row = LinearLayout(ctx)
        row.setOrientation(LinearLayout.VERTICAL)
        row.setPadding(0, AndroidUtilities.dp(8), 0, AndroidUtilities.dp(8))

        dt = datetime.datetime.fromtimestamp(rec["time"]).strftime("%H:%M:%S")
        event_label = "❌ Удалено" if rec["event"] == "deleted" else "✏️ Изменено"
        header = TextView(ctx)
        header.setText(f"{event_label} • {rec['sender']} • {dt} • {rec['media']}")
        header.setTextSize(14)
        row.addView(header)

        if rec.get("preview"):
            preview = TextView(ctx)
            preview.setText(rec["preview"])
            preview.setTextSize(13)
            row.addView(preview)

        del_btn = TextView(ctx)
        del_btn.setText("✕ Удалить из кеша")
        del_btn.setTextSize(12)
        del_btn.setTextColor(0xFF757575)
        del_btn.setOnClickListener(lambda v: (
            _cache.get(dialog_id, []).remove(rec) if rec in _cache.get(dialog_id, []) else None,
            sheet.dismiss()
        ))
        row.addView(del_btn)
        return row

    def _clear_chat(self, dialog_id):
        _cache.pop(dialog_id, None)

    def clear_all(self):
        _cache.clear()
        _daily_stats.clear()

    # -------- Настройки --------
    def create_settings(self):
        return [
            Header(text="Deleted & Edited Messages"),
            Switch(key="show_toast", text="Уведомление при удалении/изменении", default=True),
            Input(key="limit_per_day", text="Дневной лимит (10-1000)", default="1000"),
            Divider(),
            Text(text="Кеш очищается при выгрузке плагина."),
        ]

    def on_plugin_unload(self):
        self.clear_all()
        self.logger.info("DeletedMessages unloaded")