import dns.resolver

from app.config import settings
from app.schemas import DomainVerifyResponse


def normalize_host(raw: str) -> str:
    host = raw.strip().lower()
    if host.startswith(("http://", "https://")):
        host = host.split("://", 1)[1]
    host = host.split("/", 1)[0]
    host = host.split(":", 1)[0]
    return host.rstrip(".")


def _query_records(host: str, rtype: str) -> list[str]:
    resolver = dns.resolver.Resolver()
    resolver.lifetime = 5.0
    resolver.timeout = 3.0
    try:
        answers = resolver.resolve(host, rtype)
        return [str(rdata).rstrip(".").lower() for rdata in answers]
    except Exception:
        return []


def verify_domain_dns(host: str, expected_target: str | None = None) -> DomainVerifyResponse:
    """
    Verify that a customer custom domain points to CNAME_TARGET
    (e.g., ai-marketing.plusclouds.com) via CNAME or matching A record.
    """
    clean_host = normalize_host(host)
    target = normalize_host(expected_target or settings.cname_target)

    # Root CNAME target is always considered valid
    if clean_host == target:
        return DomainVerifyResponse(
            host=clean_host,
            expected_cname_target=target,
            verified=True,
            matched_via="root_target",
            message="Root CNAME target domain is verified directly.",
        )

    cname_records = _query_records(clean_host, "CNAME")
    a_records = _query_records(clean_host, "A")
    target_a_records = _query_records(target, "A")

    # 1. Direct CNAME match
    if any(c == target for c in cname_records):
        return DomainVerifyResponse(
            host=clean_host,
            expected_cname_target=target,
            verified=True,
            matched_via="cname",
            cname_records=cname_records,
            a_records=a_records,
            target_a_records=target_a_records,
            message=f"CNAME record verified: {clean_host} -> {target}",
        )

    # 2. CNAME flattening / proxy / direct A record IP match
    if a_records and target_a_records and set(a_records).intersection(set(target_a_records)):
        return DomainVerifyResponse(
            host=clean_host,
            expected_cname_target=target,
            verified=True,
            matched_via="a_record_match",
            cname_records=cname_records,
            a_records=a_records,
            target_a_records=target_a_records,
            message=f"Verified via matching A record(s): {clean_host} -> {sorted(set(a_records) & set(target_a_records))}",
        )

    return DomainVerifyResponse(
        host=clean_host,
        expected_cname_target=target,
        verified=False,
        cname_records=cname_records,
        a_records=a_records,
        target_a_records=target_a_records,
        message=(
            f"DNS record does not match yet. Please add the following CNAME record in your DNS provider: "
            f"{clean_host} -> {target}"
        ),
    )
