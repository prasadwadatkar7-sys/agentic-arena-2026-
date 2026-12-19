from fastapi.testclient import TestClient

from zynora import app

client = TestClient(app)


def test_health_and_fault_gate():
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["simulation_only"] is True

    client.post("/sim/fault", json={"mode": "db_lock_corruption"})
    gated = client.post("/agent/heal", json={"approve_high_risk": False}).json()
    assert gated["lifecycle_state"] == "PENDING_APPROVAL"
