from django.conf import settings
from django.utils.functional import SimpleLazyObject


def site(request):
    def has_unread():
        return request.user.emails.filter(sent_at__isnull=False, read_at=None).exists()

    return {"has_unread": SimpleLazyObject(has_unread), "contact_email": settings.CONTACT_EMAIL}
