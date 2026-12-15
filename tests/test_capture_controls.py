from n_crash import capture_controls


def test_recovery_waits_for_a_closed_feed_and_reloads_once_per_outage(monkeypatch):
    now = 100
    monkeypatch.setattr(capture_controls, "monotonic", lambda: now)
    controls = capture_controls.CaptureControls()
    client = "a" * 32
    controls.paired(client, supports_recovery=True)
    initial, _ = controls.exchange(client, "receiving", "")
    assert controls.exchange(client, "reconnecting", initial + ":ok") is None
    now += capture_controls.RECONNECT_GRACE
    assert controls.exchange(client, "reconnecting", "") is None
    controls.set_auto_recovery(True)
    assert controls.exchange(client, "quiet", "") is None
    assert controls.exchange(client, "reconnecting", "") is None
    now += capture_controls.RECONNECT_GRACE
    identifier, action = controls.exchange(client, "reconnecting", "")
    assert action == "recover"
    assert controls.exchange(client, "receiving", "") is None

    now += capture_controls.RECOVERY_COOLDOWN
    assert controls.exchange(client, "reconnecting", "") is None
    now += capture_controls.RECONNECT_GRACE
    identifier, action = controls.exchange(client, "reconnecting", "")
    assert action == "recover"
    assert controls.exchange(client, "reconnecting", identifier + ":ok") is None
    now += 2 * capture_controls.RECOVERY_COOLDOWN
    assert controls.exchange(client, "reconnecting", "") is None
