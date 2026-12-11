"""轻量级 Prometheus 指标注册表，不依赖特定监控平台或第三方 SDK。"""

from collections import defaultdict
from threading import Lock


class MetricsRegistry:
    """记录 HTTP 请求量、耗时、在途请求与工程化拒绝次数。"""

    _LATENCY_BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)

    def __init__(self) -> None:
        self._lock = Lock()
        self._requests: dict[tuple[str, str, int], int] = defaultdict(int)
        self._latency_count: dict[tuple[str, str], int] = defaultdict(int)
        self._latency_sum: dict[tuple[str, str], float] = defaultdict(float)
        self._latency_buckets: dict[tuple[str, str, float], int] = defaultdict(int)
        self._rejections: dict[str, int] = defaultdict(int)
        self._retrieval_count = 0
        self._retrieval_empty_count = 0
        self._retrieval_duration_sum = 0.0
        self._retrieval_duration_buckets: dict[float, int] = defaultdict(int)
        self._rag_count = 0
        self._rag_no_result_count = 0
        self._rag_invalid_citation_count = 0
        self._rag_duration_sum = 0.0
        self._rag_duration_buckets: dict[float, int] = defaultdict(int)
        self._agent_count: dict[str, int] = defaultdict(int)
        self._agent_duration_sum: dict[str, float] = defaultdict(float)
        self._agent_duration_buckets: dict[tuple[str, float], int] = defaultdict(int)
        self._memory_retrieval_count = 0
        self._memory_retrieval_result_count = 0
        self._memory_retrieval_duration_sum = 0.0
        self._memory_retrieval_duration_buckets: dict[float, int] = defaultdict(int)
        self._memory_extraction_count = 0
        self._memory_extraction_duration_sum = 0.0
        self._memory_extraction_duration_buckets: dict[float, int] = defaultdict(int)
        self._memory_saved_count = 0
        self._memory_updated_count = 0
        self._memory_rejected_count = 0
        self._security_decisions: dict[tuple[str, str, str], int] = defaultdict(int)
        self._in_progress = 0

    def request_started(self) -> None:
        with self._lock:
            self._in_progress += 1

    def request_finished(self, method: str, route: str, status: int, seconds: float) -> None:
        labels = (method, route)
        with self._lock:
            self._in_progress = max(0, self._in_progress - 1)
            self._requests[(method, route, status)] += 1
            self._latency_count[labels] += 1
            self._latency_sum[labels] += seconds
            for bucket in self._LATENCY_BUCKETS:
                if seconds <= bucket:
                    self._latency_buckets[(method, route, bucket)] += 1

    def rejected(self, reason: str) -> None:
        with self._lock:
            self._rejections[reason] += 1

    def retrieval_finished(self, *, seconds: float, result_count: int) -> None:
        """记录检索耗时和空结果，避免把 query、原文或向量写入指标标签。"""

        with self._lock:
            self._retrieval_count += 1
            self._retrieval_duration_sum += seconds
            if result_count == 0:
                self._retrieval_empty_count += 1
            for bucket in self._LATENCY_BUCKETS:
                if seconds <= bucket:
                    self._retrieval_duration_buckets[bucket] += 1

    def rag_finished(
        self, *, seconds: float, no_result: bool, invalid_citations: int
    ) -> None:
        """记录 RAG 完成、无资料与无效引用，不使用用户或知识库高基数标签。"""

        with self._lock:
            self._rag_count += 1
            self._rag_duration_sum += seconds
            self._rag_invalid_citation_count += max(0, invalid_citations)
            if no_result:
                self._rag_no_result_count += 1
            for bucket in self._LATENCY_BUCKETS:
                if seconds <= bucket:
                    self._rag_duration_buckets[bucket] += 1

    def agent_finished(self, *, status: str, seconds: float) -> None:
        """记录 Agent 终态与耗时；不使用 task/user 等高基数标签。"""

        with self._lock:
            self._agent_count[status] += 1
            self._agent_duration_sum[status] += seconds
            for bucket in self._LATENCY_BUCKETS:
                if seconds <= bucket:
                    self._agent_duration_buckets[(status, bucket)] += 1

    def memory_retrieval_finished(self, *, seconds: float, result_count: int) -> None:
        """记录 Memory 检索次数、结果数和耗时，不使用正文或用户标签。"""

        with self._lock:
            self._memory_retrieval_count += 1
            self._memory_retrieval_result_count += max(0, result_count)
            self._memory_retrieval_duration_sum += seconds
            for bucket in self._LATENCY_BUCKETS:
                if seconds <= bucket:
                    self._memory_retrieval_duration_buckets[bucket] += 1

    def memory_extraction_finished(self, *, seconds: float) -> None:
        """记录自动提取耗时，不记录输入、输出或候选正文。"""

        with self._lock:
            self._memory_extraction_count += 1
            self._memory_extraction_duration_sum += seconds
            for bucket in self._LATENCY_BUCKETS:
                if seconds <= bucket:
                    self._memory_extraction_duration_buckets[bucket] += 1

    def memory_rejected(self, count: int = 1) -> None:
        with self._lock:
            self._memory_rejected_count += max(0, count)

    def memory_write_finished(self, action: str) -> None:
        """将 Manager 动作归入保存、更新或拒绝三类稳定指标。"""

        with self._lock:
            if action in {"insert", "merge"}:
                self._memory_saved_count += 1
            elif action in {"update", "supersede"}:
                self._memory_updated_count += 1
            elif action in {"rejected", "confirmation_required"}:
                self._memory_rejected_count += 1

    def security_decision(
        self, *, decision: str, risk_level: str, reason: str
    ) -> None:
        """记录低基数安全决策；不把 tenant/user/resource 放进指标标签。"""

        with self._lock:
            self._security_decisions[(decision, risk_level, reason)] += 1

    @staticmethod
    def _labels(**values: object) -> str:
        encoded = ",".join(f'{key}="{str(value).replace(chr(34), chr(92) + chr(34))}"' for key, value in values.items())
        return "{" + encoded + "}"

    def render(self) -> str:
        """生成 Prometheus text exposition format。"""

        with self._lock:
            requests = dict(self._requests)
            counts = dict(self._latency_count)
            sums = dict(self._latency_sum)
            buckets = dict(self._latency_buckets)
            rejections = dict(self._rejections)
            retrieval_count = self._retrieval_count
            retrieval_empty_count = self._retrieval_empty_count
            retrieval_duration_sum = self._retrieval_duration_sum
            retrieval_duration_buckets = dict(self._retrieval_duration_buckets)
            rag_count = self._rag_count
            rag_no_result_count = self._rag_no_result_count
            rag_invalid_citation_count = self._rag_invalid_citation_count
            rag_duration_sum = self._rag_duration_sum
            rag_duration_buckets = dict(self._rag_duration_buckets)
            agent_count = dict(self._agent_count)
            agent_duration_sum = dict(self._agent_duration_sum)
            agent_duration_buckets = dict(self._agent_duration_buckets)
            memory_retrieval_count = self._memory_retrieval_count
            memory_retrieval_result_count = self._memory_retrieval_result_count
            memory_retrieval_duration_sum = self._memory_retrieval_duration_sum
            memory_retrieval_duration_buckets = dict(
                self._memory_retrieval_duration_buckets
            )
            memory_extraction_count = self._memory_extraction_count
            memory_extraction_duration_sum = self._memory_extraction_duration_sum
            memory_extraction_duration_buckets = dict(
                self._memory_extraction_duration_buckets
            )
            memory_saved_count = self._memory_saved_count
            memory_updated_count = self._memory_updated_count
            memory_rejected_count = self._memory_rejected_count
            security_decisions = dict(self._security_decisions)
            in_progress = self._in_progress

        lines = [
            "# HELP llm_backend_http_requests_total Total HTTP requests.",
            "# TYPE llm_backend_http_requests_total counter",
        ]
        for (method, route, status), value in sorted(requests.items()):
            lines.append(
                "llm_backend_http_requests_total"
                + self._labels(method=method, route=route, status=status)
                + f" {value}"
            )
        lines.extend(
            [
                "# HELP llm_backend_http_request_duration_seconds HTTP request latency.",
                "# TYPE llm_backend_http_request_duration_seconds histogram",
            ]
        )
        for method, route in sorted(counts):
            for bucket in self._LATENCY_BUCKETS:
                value = buckets.get((method, route, bucket), 0)
                lines.append(
                    "llm_backend_http_request_duration_seconds_bucket"
                    + self._labels(method=method, route=route, le=bucket)
                    + f" {value}"
                )
            count = counts[(method, route)]
            lines.append(
                "llm_backend_http_request_duration_seconds_bucket"
                + self._labels(method=method, route=route, le="+Inf")
                + f" {count}"
            )
            lines.append(
                "llm_backend_http_request_duration_seconds_count"
                + self._labels(method=method, route=route)
                + f" {count}"
            )
            lines.append(
                "llm_backend_http_request_duration_seconds_sum"
                + self._labels(method=method, route=route)
                + f" {sums[(method, route)]:.9f}"
            )
        lines.extend(
            [
                "# HELP llm_backend_http_requests_in_progress Current HTTP requests.",
                "# TYPE llm_backend_http_requests_in_progress gauge",
                f"llm_backend_http_requests_in_progress {in_progress}",
                "# HELP llm_backend_request_rejections_total Requests rejected by protection controls.",
                "# TYPE llm_backend_request_rejections_total counter",
            ]
        )
        for reason, value in sorted(rejections.items()):
            lines.append(
                "llm_backend_request_rejections_total"
                + self._labels(reason=reason)
                + f" {value}"
            )
        lines.extend(
            [
                "# HELP llm_backend_rag_retrieval_total Total RAG retrieval operations.",
                "# TYPE llm_backend_rag_retrieval_total counter",
                f"llm_backend_rag_retrieval_total {retrieval_count}",
                "# HELP llm_backend_rag_retrieval_empty_total RAG retrievals with no results.",
                "# TYPE llm_backend_rag_retrieval_empty_total counter",
                f"llm_backend_rag_retrieval_empty_total {retrieval_empty_count}",
                "# HELP llm_backend_rag_retrieval_duration_seconds RAG retrieval latency.",
                "# TYPE llm_backend_rag_retrieval_duration_seconds histogram",
            ]
        )
        for bucket in self._LATENCY_BUCKETS:
            lines.append(
                "llm_backend_rag_retrieval_duration_seconds_bucket"
                + self._labels(le=bucket)
                + f" {retrieval_duration_buckets.get(bucket, 0)}"
            )
        lines.extend(
            [
                "llm_backend_rag_retrieval_duration_seconds_bucket"
                + self._labels(le="+Inf")
                + f" {retrieval_count}",
                f"llm_backend_rag_retrieval_duration_seconds_count {retrieval_count}",
                "llm_backend_rag_retrieval_duration_seconds_sum "
                + f"{retrieval_duration_sum:.9f}",
            ]
        )
        lines.extend(
            [
                "# HELP llm_backend_rag_chat_total Total completed RAG chat operations.",
                "# TYPE llm_backend_rag_chat_total counter",
                f"llm_backend_rag_chat_total {rag_count}",
                "# HELP llm_backend_rag_chat_no_result_total RAG chats completed without context.",
                "# TYPE llm_backend_rag_chat_no_result_total counter",
                f"llm_backend_rag_chat_no_result_total {rag_no_result_count}",
                "# HELP llm_backend_rag_invalid_citations_total Unknown model citations removed by the backend.",
                "# TYPE llm_backend_rag_invalid_citations_total counter",
                f"llm_backend_rag_invalid_citations_total {rag_invalid_citation_count}",
                "# HELP llm_backend_rag_chat_duration_seconds Completed RAG chat latency.",
                "# TYPE llm_backend_rag_chat_duration_seconds histogram",
            ]
        )
        for bucket in self._LATENCY_BUCKETS:
            lines.append(
                "llm_backend_rag_chat_duration_seconds_bucket"
                + self._labels(le=bucket)
                + f" {rag_duration_buckets.get(bucket, 0)}"
            )
        lines.extend(
            [
                "llm_backend_rag_chat_duration_seconds_bucket"
                + self._labels(le="+Inf")
                + f" {rag_count}",
                f"llm_backend_rag_chat_duration_seconds_count {rag_count}",
                f"llm_backend_rag_chat_duration_seconds_sum {rag_duration_sum:.9f}",
            ]
        )
        lines.extend(
            [
                "# HELP llm_backend_agent_runs_total Completed Agent runs by terminal status.",
                "# TYPE llm_backend_agent_runs_total counter",
            ]
        )
        for status, count in sorted(agent_count.items()):
            lines.append(
                "llm_backend_agent_runs_total"
                + self._labels(status=status)
                + f" {count}"
            )
        lines.extend(
            [
                "# HELP llm_backend_agent_run_duration_seconds Agent run latency.",
                "# TYPE llm_backend_agent_run_duration_seconds histogram",
            ]
        )
        for status, count in sorted(agent_count.items()):
            for bucket in self._LATENCY_BUCKETS:
                lines.append(
                    "llm_backend_agent_run_duration_seconds_bucket"
                    + self._labels(status=status, le=bucket)
                    + f" {agent_duration_buckets.get((status, bucket), 0)}"
                )
            lines.append(
                "llm_backend_agent_run_duration_seconds_bucket"
                + self._labels(status=status, le="+Inf")
                + f" {count}"
            )
            lines.append(
                "llm_backend_agent_run_duration_seconds_count"
                + self._labels(status=status)
                + f" {count}"
            )
            lines.append(
                "llm_backend_agent_run_duration_seconds_sum"
                + self._labels(status=status)
                + f" {agent_duration_sum[status]:.9f}"
            )
        lines.extend(
            [
                "# HELP llm_backend_memory_retrieval_total Total Agent memory retrieval operations.",
                "# TYPE llm_backend_memory_retrieval_total counter",
                f"llm_backend_memory_retrieval_total {memory_retrieval_count}",
                "# HELP llm_backend_memory_retrieval_results_total Total memories returned to context builders.",
                "# TYPE llm_backend_memory_retrieval_results_total counter",
                f"llm_backend_memory_retrieval_results_total {memory_retrieval_result_count}",
                "# HELP llm_backend_memory_retrieval_duration_seconds Agent memory retrieval latency.",
                "# TYPE llm_backend_memory_retrieval_duration_seconds histogram",
            ]
        )
        for bucket in self._LATENCY_BUCKETS:
            lines.append(
                "llm_backend_memory_retrieval_duration_seconds_bucket"
                + self._labels(le=bucket)
                + f" {memory_retrieval_duration_buckets.get(bucket, 0)}"
            )
        lines.extend(
            [
                "llm_backend_memory_retrieval_duration_seconds_bucket"
                + self._labels(le="+Inf")
                + f" {memory_retrieval_count}",
                f"llm_backend_memory_retrieval_duration_seconds_count {memory_retrieval_count}",
                "llm_backend_memory_retrieval_duration_seconds_sum "
                + f"{memory_retrieval_duration_sum:.9f}",
                "# HELP llm_backend_memory_extraction_duration_seconds Agent memory extraction latency.",
                "# TYPE llm_backend_memory_extraction_duration_seconds histogram",
            ]
        )
        for bucket in self._LATENCY_BUCKETS:
            lines.append(
                "llm_backend_memory_extraction_duration_seconds_bucket"
                + self._labels(le=bucket)
                + f" {memory_extraction_duration_buckets.get(bucket, 0)}"
            )
        lines.extend(
            [
                "llm_backend_memory_extraction_duration_seconds_bucket"
                + self._labels(le="+Inf")
                + f" {memory_extraction_count}",
                f"llm_backend_memory_extraction_duration_seconds_count {memory_extraction_count}",
                "llm_backend_memory_extraction_duration_seconds_sum "
                + f"{memory_extraction_duration_sum:.9f}",
                "# HELP llm_backend_memory_saved_total Memories inserted or deduplicated by Agent hooks.",
                "# TYPE llm_backend_memory_saved_total counter",
                f"llm_backend_memory_saved_total {memory_saved_count}",
                "# HELP llm_backend_memory_updated_total Memories updated or superseded by Agent hooks.",
                "# TYPE llm_backend_memory_updated_total counter",
                f"llm_backend_memory_updated_total {memory_updated_count}",
                "# HELP llm_backend_memory_rejected_total Memory candidates rejected by policy or management.",
                "# TYPE llm_backend_memory_rejected_total counter",
                f"llm_backend_memory_rejected_total {memory_rejected_count}",
                "# HELP llm_backend_security_decisions_total Security policy decisions.",
                "# TYPE llm_backend_security_decisions_total counter",
            ]
        )
        for (decision, risk_level, reason), count in sorted(
            security_decisions.items()
        ):
            lines.append(
                "llm_backend_security_decisions_total"
                + self._labels(
                    decision=decision, risk_level=risk_level, reason=reason
                )
                + f" {count}"
            )
        return "\n".join(lines) + "\n"
