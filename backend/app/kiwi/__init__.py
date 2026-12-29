"""Kiwi Services (owner, 2026-12-17): one Telegram account for every Kiwi service.

registry.py  the services, their status (available only with a handler in code), KIWI_SERVICES_MODE
ledger.py    the shared usage ledger, genuine-use days, allowances per tier, costs, registered and active numbers
cards.py     the photo cards (the canonical Kiwi mascot, Price Chat green)
tg.py        the "🥝 Kiwi Services" menu in the bot: one message edited in place (callbacks "svc:*")
notify.py    Notify me: one message per subscriber when a service opens (job kiwi.notify)
admin.py     the Admin › Kiwi Services report
"""
