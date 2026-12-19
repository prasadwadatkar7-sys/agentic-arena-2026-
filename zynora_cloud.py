from __future__ import annotations

import os
import threading
import time
from typing import Any, Literal

CloudProvider = Literal["on-prem", "aws", "azure"]

CLOUD_CATALOG: dict[str, dict[str, Any]] = {
    "on-prem": {
        "provider": "on-prem",
        "display_name": "On-Prem Core",
        "region": os.getenv("ZYNORA_ONPREM_REGION", "dc-mumbai-01"),
        "services": ["Checkout API", "Ticket Worker", "SQLite Order Ledger"],
        "mode_label": "simulation",
        "fault_catalog": {
            "silent_ticket_drop": {
                "label": "Silent Ticket Drop",
                "service": "Ticket Worker",
                "action": "pause_retry_storm",
                "requires_approval": False,
                "hypothesis": "HTTP 200 masks silent ticket drop after checkout confirmation.",
                "severity": "high",
            },
            "stuck_queue": {
                "label": "Stuck Queue",
                "service": "Ticket Worker",
                "action": "drain_stuck_queue",
                "requires_approval": False,
                "hypothesis": "Confirmed checkout orders are stalled in the issuance queue.",
                "severity": "medium",
            },
            "replay_burst": {
                "label": "Replay Burst",
                "service": "Checkout API",
                "action": "replay_idempotent_batch",
                "requires_approval": False,
                "hypothesis": "Duplicate replay burst saturating ticket ingestion pipeline.",
                "severity": "high",
            },
            "db_lock_corruption": {
                "label": "DB Lock / Schema",
                "service": "SQLite Order Ledger",
                "action": "reset_schema_migration",
                "requires_approval": True,
                "hypothesis": "Database write lock or schema drift silently breaks persistence.",
                "severity": "critical",
            },
        },
    },
    "aws": {
        "provider": "aws",
        "display_name": "Amazon Web Services",
        "region": os.getenv("AWS_REGION", os.getenv("AWS_DEFAULT_REGION", "ap-south-1")),
        "services": ["ECS Fargate", "SQS Orders DLQ", "RDS PostgreSQL", "CloudWatch Alarms"],
        "mode_label": "configured" if os.getenv("AWS_ACCESS_KEY_ID") else "simulation",
        "fault_catalog": {
            "ecs_task_crash": {
                "label": "ECS Task CrashLoop",
                "service": "ECS Fargate",
                "action": "restart_ecs_task",
                "requires_approval": False,
                "hypothesis": "ECS Fargate task repeatedly exiting with OOM / health check timeout.",
                "severity": "high",
            },
            "sqs_dlq_spike": {
                "label": "SQS DLQ Spike",
                "service": "SQS Orders DLQ",
                "action": "redrive_sqs_dlq",
                "requires_approval": False,
                "hypothesis": "Dead-letter queue backlog growing due to downstream throttling.",
                "severity": "medium",
            },
            "lambda_throttle": {
                "label": "Lambda Throttling",
                "service": "ECS Fargate",
                "action": "scale_lambda_concurrency",
                "requires_approval": False,
                "hypothesis": "Concurrent execution ceiling hit on ticket-dispatch Lambda.",
                "severity": "medium",
            },
            "rds_failover_lock": {
                "label": "RDS Writer Lock",
                "service": "RDS PostgreSQL",
                "action": "failover_rds_writer",
                "requires_approval": True,
                "hypothesis": "RDS primary writer lock saturation blocking checkout commits.",
                "severity": "critical",
            },
        },
    },
    "azure": {
        "provider": "azure",
        "display_name": "Microsoft Azure",
        "region": os.getenv("AZURE_LOCATION", "centralindia"),
        "services": ["AKS Cluster", "Service Bus DLQ", "Azure SQL DB", "Azure Monitor"],
        "mode_label": "configured" if os.getenv("AZURE_SUBSCRIPTION_ID") else "simulation",
        "fault_catalog": {
            "aks_pod_eviction": {
                "label": "AKS Pod Eviction",
                "service": "AKS Cluster",
                "action": "restart_aks_deployment",
                "requires_approval": False,
                "hypothesis": "AKS node memory pressure evicted critical checkout pods.",
                "severity": "high",
            },
            "service_bus_backlog": {
                "label": "Service Bus Backlog",
                "service": "Service Bus DLQ",
                "action": "drain_service_bus_dlq",
                "requires_approval": False,
                "hypothesis": "Unprocessed order messages accumulating in Azure Service Bus DLQ.",
                "severity": "medium",
            },
            "function_cold_latency": {
                "label": "Function Latency",
                "service": "AKS Cluster",
                "action": "warm_azure_function_pool",
                "requires_approval": False,
                "hypothesis": "Azure Function cold-start spikes pushing checkout p95 above SLA.",
                "severity": "medium",
            },
            "azure_sql_deadlock": {
                "label": "Azure SQL Deadlock",
                "service": "Azure SQL DB",
                "action": "reset_azure_sql_pool",
                "requires_approval": True,
                "hypothesis": "Azure SQL connection pool deadlock halting order reconciliation.",
                "severity": "critical",
            },
        },
    },
}


class CloudRegistry:
    """Thread-safe multi-cloud simulation registry (On-Prem, AWS, Azure)."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        now = time.time()
        self._states: dict[str, dict[str, Any]] = {
            "aws": {
                "provider": "aws",
                "status": "HEALTHY",
                "fault_mode": "none",
                "pending_messages": 0,
                "latency_ms": 62.0,
                "error_rate": 0.2,
                "cpu_pct": 28.0,
                "memory_pct": 41.0,
                "health_score": 98.0,
                "approved_high_risk": False,
                "last_action": None,
                "last_updated": now,
                "heals_completed": 0,
                "simulation_only": True,
            },
            "azure": {
                "provider": "azure",
                "status": "HEALTHY",
                "fault_mode": "none",
                "pending_messages": 0,
                "latency_ms": 68.0,
                "error_rate": 0.3,
                "cpu_pct": 31.0,
                "memory_pct": 44.0,
                "health_score": 97.0,
                "approved_high_risk": False,
                "last_action": None,
                "last_updated": now,
                "heals_completed": 0,
                "simulation_only": True,
            },
        }

    def get_fault_meta(self, provider: str, fault_mode: str) -> dict[str, Any] | None:
        cat = CLOUD_CATALOG.get(provider)
        if not cat:
            return None
        return cat["fault_catalog"].get(fault_mode)

    def valid_providers(self) -> list[str]:
        return list(CLOUD_CATALOG.keys())

    def get_cloud_state(self, provider: str) -> dict[str, Any]:
        with self._lock:
            meta = CLOUD_CATALOG[provider]
            st = dict(self._states[provider])
            st["display_name"] = meta["display_name"]
            st["region"] = meta["region"]
            st["services"] = list(meta["services"])
            st["mode_label"] = meta["mode_label"]
            st["available_faults"] = [
                {"mode": k, **v} for k, v in meta["fault_catalog"].items()
            ]
            return st

    def snapshot_all(self, onprem_state: dict[str, Any]) -> dict[str, dict[str, Any]]:
        onprem_fault = onprem_state.get("fault_mode", "none")
        onprem_pending = int(onprem_state.get("pending_orders", 0) or 0)
        onprem_delayed = int(onprem_state.get("delayed_burst", 0) or 0)
        onprem_healthy = onprem_fault == "none" and onprem_pending == 0 and onprem_delayed == 0

        onprem_latency = 42.0 if onprem_healthy else min(980.0, 140.0 + onprem_pending * 14.0 + onprem_delayed * 20.0)
        onprem_error = 0.1 if onprem_healthy else min(65.0, 4.5 + onprem_pending * 0.9 + onprem_delayed * 1.5)
        onprem_cpu = 24.0 if onprem_healthy else min(96.0, 52.0 + onprem_pending * 1.2 + onprem_delayed * 1.8)
        onprem_mem = 38.0 if onprem_healthy else min(95.0, 56.0 + onprem_pending * 0.7)
        if onprem_fault == "db_lock_corruption":
            onprem_latency = max(onprem_latency, 640.0)
            onprem_error = max(onprem_error, 38.0)
            onprem_cpu = max(onprem_cpu, 84.0)
        onprem_score = max(5.0, round(100.0 - onprem_error * 1.4 - max(0.0, onprem_latency - 120.0) * 0.05 - onprem_pending * 0.6, 1))
        if onprem_healthy:
            onprem_score = max(onprem_score, 96.0)

        meta = CLOUD_CATALOG["on-prem"]
        out: dict[str, dict[str, Any]] = {
            "on-prem": {
                "provider": "on-prem",
                "display_name": meta["display_name"],
                "region": meta["region"],
                "services": list(meta["services"]),
                "mode_label": meta["mode_label"],
                "status": "HEALTHY" if onprem_healthy else ("CRITICAL" if onprem_fault == "db_lock_corruption" else "DEGRADED"),
                "fault_mode": onprem_fault,
                "pending_messages": onprem_pending + onprem_delayed,
                "pending_orders": onprem_pending,
                "delayed_burst": onprem_delayed,
                "latency_ms": round(onprem_latency, 1),
                "error_rate": round(onprem_error, 2),
                "cpu_pct": round(onprem_cpu, 1),
                "memory_pct": round(onprem_mem, 1),
                "health_score": onprem_score,
                "approved_high_risk": bool(onprem_state.get("approved_high_risk", False)),
                "last_updated": time.time(),
                "simulation_only": True,
                "available_faults": [{"mode": k, **v} for k, v in meta["fault_catalog"].items()],
            }
        }
        for p in ("aws", "azure"):
            out[p] = self.get_cloud_state(p)
        return out

    def inject_fault(
        self,
        provider: str,
        mode: str,
        pending_messages: int = 10,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if provider not in ("aws", "azure"):
            raise ValueError(f"Unsupported cloud provider: {provider}")
        cat = CLOUD_CATALOG[provider]["fault_catalog"]
        if mode != "none" and mode not in cat:
            raise ValueError(f"Unknown fault '{mode}' for {provider}. Valid: none, {', '.join(cat.keys())}")

        with self._lock:
            before = dict(self._states[provider])
            st = self._states[provider]
            st["approved_high_risk"] = False
            st["last_updated"] = time.time()
            if mode == "none":
                st["fault_mode"] = "none"
                st["status"] = "HEALTHY"
                st["pending_messages"] = 0
                st["latency_ms"] = 62.0 if provider == "aws" else 68.0
                st["error_rate"] = 0.2 if provider == "aws" else 0.3
                st["cpu_pct"] = 28.0 if provider == "aws" else 31.0
                st["memory_pct"] = 41.0 if provider == "aws" else 44.0
                st["health_score"] = 98.0 if provider == "aws" else 97.0
                st["last_action"] = "manual_reset"
            else:
                meta = cat[mode]
                is_crit = meta["severity"] == "critical"
                qty = max(pending_messages, 6)
                st["fault_mode"] = mode
                st["status"] = "CRITICAL" if is_crit else "DEGRADED"
                st["pending_messages"] = qty
                st["latency_ms"] = round(min(990.0, 260.0 + qty * 16.0 + (260.0 if is_crit else 0.0)), 1)
                st["error_rate"] = round(min(70.0, 8.0 + qty * 1.1 + (22.0 if is_crit else 0.0)), 2)
                st["cpu_pct"] = round(min(97.0, 62.0 + qty * 1.4 + (16.0 if is_crit else 0.0)), 1)
                st["memory_pct"] = round(min(96.0, 58.0 + qty * 1.1 + (14.0 if is_crit else 0.0)), 1)
                st["health_score"] = round(max(12.0, 100.0 - st["error_rate"] * 1.4 - (20.0 if is_crit else 8.0)), 1)
            after = self.get_cloud_state(provider)
            return before, after

    def resolve_fault(self, provider: str, action: str, partial: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
        if provider not in ("aws", "azure"):
            raise ValueError(f"Unsupported cloud provider: {provider}")
        with self._lock:
            before = dict(self._states[provider])
            st = self._states[provider]
            st["last_action"] = action
            st["last_updated"] = time.time()
            st["approved_high_risk"] = False
            if partial:
                st["fault_mode"] = "none"
                st["status"] = "DEGRADED"
                st["pending_messages"] = 3
                st["latency_ms"] = 148.0
                st["error_rate"] = 3.2
                st["cpu_pct"] = 48.0
                st["memory_pct"] = 54.0
                st["health_score"] = 78.0
            else:
                st["fault_mode"] = "none"
                st["status"] = "HEALTHY"
                st["pending_messages"] = 0
                st["latency_ms"] = 58.0 if provider == "aws" else 64.0
                st["error_rate"] = 0.2
                st["cpu_pct"] = 27.0 if provider == "aws" else 30.0
                st["memory_pct"] = 40.0 if provider == "aws" else 43.0
                st["health_score"] = 98.0 if provider == "aws" else 97.0
                st["heals_completed"] += 1
            after = self.get_cloud_state(provider)
            return before, after
