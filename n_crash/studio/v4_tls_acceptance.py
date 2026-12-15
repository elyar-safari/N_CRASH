"""Verify the Windows runtime against a disposable, certificate-validated loopback peer."""

from concurrent.futures import ThreadPoolExecutor
import ctypes
from hashlib import file_digest
import json
from pathlib import Path
import socket
import ssl
import sys

from ..model_provenance import software_identity


def loaded_library(name):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    get_handle = kernel.GetModuleHandleW
    get_handle.argtypes = [ctypes.c_wchar_p]
    get_handle.restype = ctypes.c_void_p
    get_path = kernel.GetModuleFileNameW
    get_path.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_ulong]
    get_path.restype = ctypes.c_ulong
    handle = get_handle(name)
    buffer = ctypes.create_unicode_buffer(32768)
    if not handle or not get_path(handle, buffer, len(buffer)):
        raise ValueError(f"The Windows process did not load {name}.")
    path = Path(buffer.value).resolve()
    if not path.is_relative_to(Path(sys.executable).resolve().parent):
        raise ValueError(f"{name} resolved outside the isolated executable directory.")
    with path.open("rb") as stream:
        return {"path": str(path), "sha256": file_digest(stream, "sha256").hexdigest()}


def handshake(fixture, protocol, *, hostname="localhost", trusted=True):
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.minimum_version = server.maximum_version = protocol
    server.load_cert_chain(fixture / "server.pem", fixture / "server-key.pem")
    client = ssl.create_default_context(cafile=str(fixture / "ca.pem") if trusted else None)
    client.minimum_version = client.maximum_version = protocol
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as worker:
        listener.bind(("127.0.0.1", 0))
        listener.settimeout(5)
        listener.listen(1)

        def exchange():
            connection, _ = listener.accept()
            with connection:
                try:
                    with server.wrap_socket(connection, server_side=True) as secured:
                        if secured.recv(1) != b"V":
                            raise ValueError("The TLS peer did not receive the expected byte.")
                        secured.sendall(b"4")
                except (ssl.SSLError, ConnectionResetError):
                    if trusted and hostname == "localhost":
                        raise

        peer = worker.submit(exchange)
        try:
            with socket.create_connection(listener.getsockname(), timeout=5) as connection:
                with client.wrap_socket(connection, server_hostname=hostname) as secured:
                    secured.sendall(b"V")
                    if secured.recv(1) != b"4":
                        raise ValueError("The TLS client did not receive the expected byte.")
                    result = {"protocol": secured.version(), "cipher": secured.cipher()[0], "verified": True}
        except ssl.SSLCertVerificationError as error:
            result = {"verified": False, "verify_code": error.verify_code, "verify_message": error.verify_message}
        peer.result()
    return result


def audit(fixture, output):
    results = [handshake(fixture, protocol) for protocol in (ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3)]
    wrong_host = handshake(fixture, ssl.TLSVersion.TLSv1_3, hostname="wrong.localhost")
    untrusted = handshake(fixture, ssl.TLSVersion.TLSv1_3, trusted=False)
    if ([result.get("protocol") for result in results] != ["TLSv1.2", "TLSv1.3"]
            or wrong_host["verified"] or untrusted["verified"]):
        raise ValueError("The frozen OpenSSL runtime failed certificate-validated TLS acceptance.")
    data = {"build": software_identity(), "openssl": ssl.OPENSSL_VERSION, "trusted": results,
            "hostname_mismatch": wrong_host, "untrusted_ca": untrusted,
            "loaded_libraries": {name: loaded_library(name) for name in ("libcrypto-3-x64.dll", "libssl-3-x64.dll")}}
    with output.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2)
