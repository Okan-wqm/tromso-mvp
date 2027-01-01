"""Which language a request is shown in. Django's LocaleMiddleware negotiates it (cookie, then the
browser's Accept-Language, then LANGUAGE_CODE); a signed-in person who has saved a language on their
account gets that one instead, on every device. The language switcher (core.views.set_language) sets
the cookie and saves the account; the sign-in pages have no person yet, so they use the cookie alone. A password set
from an account e-mail's link puts the person's saved language in the cookie too (core.views.SetPasswordView): the pages
after it, "Password saved" and the sign-in, have no person either."""
from django.conf import settings
from django.utils import translation
from django.utils.deprecation import MiddlewareMixin

from .models import Profile


def is_supported(language):
    return language in dict(settings.LANGUAGES)


def account_language(user):
    """The language saved on the person's account, or None while they have not chosen one."""
    profile = getattr(user, 'profile', None)
    return profile.language if profile and is_supported(profile.language) else None


def save_account_language(user, language):
    user.profile, _ = Profile.objects.update_or_create(user=user, defaults={'language': language})


def remember_in_browser(response, language):
    """The language put in the browser's own cookie, as Django's switch puts it (django.views.i18n.set_language): what the pages
    before sign-in follow."""
    response.set_cookie(settings.LANGUAGE_COOKIE_NAME, language, max_age=settings.LANGUAGE_COOKIE_AGE,
                        path=settings.LANGUAGE_COOKIE_PATH, domain=settings.LANGUAGE_COOKIE_DOMAIN,
                        secure=settings.LANGUAGE_COOKIE_SECURE, httponly=settings.LANGUAGE_COOKIE_HTTPONLY,
                        samesite=settings.LANGUAGE_COOKIE_SAMESITE)


class AccountLanguageMiddleware(MiddlewareMixin):
    """Goes after LocaleMiddleware and AuthenticationMiddleware."""

    def process_request(self, request):
        language = account_language(request.user) if request.user.is_authenticated else None
        if language:
            translation.activate(language)
            request.LANGUAGE_CODE = language


def end_request_language(**kwargs):
    """The language LocaleMiddleware or AccountLanguageMiddleware activated belongs to the request: when the response
    is closed (request_finished, after a streamed body too) the thread goes back to the default language, so what it
    runs next (another request's code before the middleware, a test after a test client's request) never inherits the
    last visitor's."""
    translation.deactivate()
