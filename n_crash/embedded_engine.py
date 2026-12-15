"""Qt WebEngine policy and passive browser observations."""

from PySide6 import QtCore, QtGui
from PySide6.QtWebEngineCore import (
    QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineUrlRequestInfo,
    QWebEngineUrlRequestInterceptor, qWebEngineChromiumVersion, qWebEngineVersion,
)
from PySide6.QtWebEngineWidgets import QWebEngineView


APPLICATION_WORLD = QWebEngineScript.ScriptWorldId.ApplicationWorld.value


def web_url(url):
    return url.isValid() and url.scheme() in ("https", "http") and bool(url.host()) and not url.userInfo()


def diagnostic_url(url):
    host = url.host()
    if url.scheme() not in ("http", "https") or not host:
        return "Local browser page" if url.scheme() == "about" else "—"
    if host not in ("ca.1xbet.com", "localhost", "127.0.0.1", "::1", "example.com"):
        return "[origin hidden]"
    authority = f"[{host}]" if ":" in host else host
    if url.port() != -1:
        authority += f":{url.port()}"
    path = url.path()
    if path in ("", "/") or host == "ca.1xbet.com" and path in (
        "/tr/games/crash", "/en/games/crash", "/fr/games/crash",
    ):
        return f"{url.scheme()}://{authority}{path}"
    return f"{url.scheme()}://{authority}/[path hidden]"


class Handshakes(QWebEngineUrlRequestInterceptor):
    """Count attempts without accessing request headers, payloads, or destinations."""

    attempted = QtCore.Signal()

    def interceptRequest(self, request):
        if request.resourceType() == QWebEngineUrlRequestInfo.ResourceType.ResourceTypeWebSocket:
            self.attempted.emit()


class BrowserPage(QWebEnginePage):
    notice = QtCore.Signal(str)
    console_error = QtCore.Signal(str)

    def acceptNavigationRequest(self, url, navigation_type, is_main_frame):
        if not is_main_frame or web_url(url) or url == QtCore.QUrl("about:blank"):
            return True
        self.notice.emit("Unsupported top-level navigation was blocked.")
        return False

    def javaScriptConsoleMessage(self, level, message, line, source):
        if level != self.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
            return
        lowered = message.casefold()
        if "websocket" in lowered:
            reason = "WebSocket console error"
        elif any(marker in lowered for marker in ("networkerror", "net::err_", "failed to fetch")):
            reason = "Network console error"
        elif any(marker in lowered for marker in ("content security policy", "cors policy")):
            reason = "Browser policy console error"
        else:
            reason = "JavaScript console error"
        origin = diagnostic_url(QtCore.QUrl(source))
        self.console_error.emit(f"{reason} · {origin} · line {max(0, line)}")

    def open_requested_window(self, request):
        if request.isUserInitiated() and web_url(request.requestedUrl()):
            request.openIn(self)
        else:
            self.notice.emit("A popup was blocked.")

    def reject_certificate(self, error):
        error.rejectCertificate()
        self.notice.emit("Chromium rejected a certificate error.")


def create_browser(profile_path, parent):
    profile = QWebEngineProfile("N_CRASH", parent)
    profile.setPersistentStoragePath(str(profile_path / "storage"))
    profile.setCachePath(str(profile_path / "cache"))
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies)
    interceptor = Handshakes(profile)
    profile.setUrlRequestInterceptor(interceptor)
    profile.downloadRequested.connect(lambda request: request.cancel())

    view = QWebEngineView(parent)
    page = BrowserPage(profile, view)
    view.setPage(page)
    page.setBackgroundColor(QtGui.QColor("#111b2b"))
    settings = page.settings()
    attributes = settings.WebAttribute
    settings.setAttribute(attributes.JavascriptEnabled, True)
    settings.setAttribute(attributes.LocalStorageEnabled, True)
    settings.setAttribute(attributes.LocalContentCanAccessFileUrls, False)
    settings.setAttribute(attributes.LocalContentCanAccessRemoteUrls, False)
    settings.setAttribute(attributes.AllowRunningInsecureContent, False)
    settings.setAttribute(attributes.WebGLEnabled, False)
    settings.setUnknownUrlSchemePolicy(settings.UnknownUrlSchemePolicy.DisallowUnknownUrlSchemes)
    page.permissionRequested.connect(lambda permission: permission.deny())
    page.certificateError.connect(page.reject_certificate)
    page.newWindowRequested.connect(page.open_requested_window)
    return profile, interceptor, view, page


def engine_version():
    return f"Qt WebEngine {qWebEngineVersion()} · Chromium {qWebEngineChromiumVersion()}"
