"""Reference tests for bounded publisher lease and stale-command fencing."""
import dataclasses
import unittest


@dataclasses.dataclass
class Owner:
    epoch: int
    generation: int
    session_id: str
    lease_until: float
    authorized: bool = True


class Reconciler:
    def __init__(self):
        self.owner = None
        self.terminated = []

    def claim(self, epoch, generation, session_id, lease_until, *, auth_available=True):
        if not auth_available:
            return False
        if self.owner:
            return False
        self.owner = Owner(epoch, generation, session_id, lease_until)
        return True

    def renew(self, epoch, generation, *, now, lease_until, auth_available=True):
        owner = self.owner
        if not auth_available or not owner or not owner.authorized:
            return False
        if (epoch, generation) != (owner.epoch, owner.generation):
            return False
        if now >= owner.lease_until or lease_until <= owner.lease_until or lease_until > now + 90.0:
            return False
        owner.lease_until = lease_until
        return True

    def revoke(self, epoch, generation):
        if not self.owner or (epoch, generation) != (self.owner.epoch, self.owner.generation):
            return False
        self.owner.authorized = False
        return True

    def terminate(self, *, epoch, generation, session_id, now):
        owner = self.owner
        if not owner or (epoch, generation, session_id) != (
            owner.epoch, owner.generation, owner.session_id
        ):
            return False
        if owner.authorized and now < owner.lease_until:
            return False
        self.terminated.append(session_id)
        self.owner = None
        return True

    def can_publish(self, epoch, generation, now):
        owner = self.owner
        return bool(owner and owner.authorized and (epoch, generation) ==
                    (owner.epoch, owner.generation) and now < owner.lease_until)


class LeaseFencingTests(unittest.TestCase):
    def setUp(self):
        self.r = Reconciler()
        self.assertTrue(self.r.claim(7, 11, "session-old", 90.0))

    def test_lease_renews_only_for_current_epoch_and_generation(self):
        self.assertFalse(self.r.claim(6, 12, "stale-epoch", 120.0))
        self.assertFalse(self.r.claim(7, 10, "stale-generation", 120.0))
        self.assertFalse(self.r.claim(8, 10, "generation-regressed-on-reconnect", 120.0))
        self.assertTrue(self.r.renew(7, 11, now=30.0, lease_until=120.0))
        self.assertFalse(self.r.renew(6, 11, now=60.0, lease_until=150.0))
        self.assertFalse(self.r.renew(7, 11, now=60.0, lease_until=151.0))
        self.assertTrue(self.r.can_publish(7, 11, 89.99))
        self.assertTrue(self.r.can_publish(7, 11, 119.99))
        self.assertFalse(self.r.can_publish(7, 11, 120.0))

    def test_expiry_and_revoke_end_active_session(self):
        self.assertFalse(self.r.terminate(epoch=7, generation=11, session_id="session-old", now=89.0))
        self.assertTrue(self.r.terminate(epoch=7, generation=11, session_id="session-old", now=90.0))
        self.assertEqual(["session-old"], self.r.terminated)
        self.assertTrue(self.r.claim(8, 12, "session-next", 180.0))
        self.assertTrue(self.r.revoke(8, 12))
        self.assertTrue(self.r.terminate(epoch=8, generation=12, session_id="session-next", now=91.0))

    def test_delayed_old_termination_cannot_stop_new_publisher(self):
        self.assertTrue(self.r.revoke(7, 11))
        self.assertTrue(self.r.terminate(epoch=7, generation=11, session_id="session-old", now=10.0))
        self.assertTrue(self.r.claim(8, 12, "session-next", 180.0))
        self.assertFalse(self.r.terminate(epoch=7, generation=11, session_id="session-old", now=91.0))
        self.assertFalse(self.r.terminate(epoch=8, generation=12, session_id="session-old", now=91.0))
        self.assertTrue(self.r.can_publish(8, 12, 91.0))

    def test_concurrent_same_path_publisher_is_rejected_until_old_session_is_gone(self):
        self.assertFalse(self.r.claim(8, 12, "session-parallel", 180.0))
        self.assertTrue(self.r.revoke(7, 11))
        self.assertTrue(self.r.terminate(epoch=7, generation=11, session_id="session-old", now=10.0))
        self.assertTrue(self.r.claim(8, 12, "session-next", 180.0))

    def test_reconnect_during_revocation_is_denied(self):
        self.assertTrue(self.r.revoke(7, 11))
        self.assertFalse(self.r.can_publish(7, 11, 10.0))
        self.assertFalse(self.r.claim(7, 11, "session-reconnect", 90.0))
        self.assertTrue(self.r.terminate(epoch=7, generation=11, session_id="session-old", now=10.0))
        self.assertTrue(self.r.claim(8, 12, "session-authorized", 180.0))

    def test_expired_session_reconciliation_after_manager_restart(self):
        snapshot = dataclasses.replace(self.r.owner)
        restarted = Reconciler()
        restarted.owner = snapshot
        self.assertFalse(restarted.can_publish(7, 11, 90.0))
        self.assertTrue(restarted.terminate(epoch=7, generation=11, session_id="session-old", now=90.0))

    def test_stale_session_identifier_is_a_noop(self):
        self.assertFalse(self.r.terminate(epoch=7, generation=11, session_id="stale-session", now=120.0))
        self.assertTrue(self.r.can_publish(7, 11, 89.0))

    def test_manager_or_authorization_outage_fails_new_publication_closed(self):
        self.assertFalse(self.r.claim(8, 12, "offline-start", 180.0, auth_available=False))
        self.assertFalse(self.r.renew(7, 11, now=30.0, lease_until=120.0, auth_available=False))
        self.assertTrue(self.r.can_publish(7, 11, 89.0))
        self.assertFalse(self.r.can_publish(7, 11, 90.0))
        self.assertTrue(self.r.terminate(epoch=7, generation=11, session_id="session-old", now=90.0))


if __name__ == "__main__":
    unittest.main()
