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
    Müşterinin custom domain'inin CNAME (veya A kaydı eşleşmesi) üzerinden
    CNAME_TARGET (örn. ai-marketing.plusclouds.com) adresine işaret edip etmediğini doğrular.
    """
    clean_host = normalize_host(host)
    target = normalize_host(expected_target or settings.cname_target)

    # Eğer doğrulanan adres zaten CNAME_TARGET'ın kendisiyse doğrudan geçerlidir
    if clean_host == target:
        return DomainVerifyResponse(
            host=clean_host,
            expected_cname_target=target,
            verified=True,
            matched_via="root_target",
            message="Ana CNAME hedef domain'i doğrudan doğrulandı.",
        )

    cname_records = _query_records(clean_host, "CNAME")
    a_records = _query_records(clean_host, "A")
    target_a_records = _query_records(target, "A")

    # 1. Doğrudan CNAME eşleşmesi
    if any(c == target for c in cname_records):
        return DomainVerifyResponse(
            host=clean_host,
            expected_cname_target=target,
            verified=True,
            matched_via="cname",
            cname_records=cname_records,
            a_records=a_records,
            target_a_records=target_a_records,
            message=f"CNAME kaydı doğrulandı: {clean_host} -> {target}",
        )

    # 2. CNAME flattening / Cloudflare proxy / doğrudan A kaydı eşleşmesi
    if a_records and target_a_records and set(a_records).intersection(set(target_a_records)):
        return DomainVerifyResponse(
            host=clean_host,
            expected_cname_target=target,
            verified=True,
            matched_via="a_record_match",
            cname_records=cname_records,
            a_records=a_records,
            target_a_records=target_a_records,
            message=f"IP (A kaydı) eşleşmesiyle doğrulandı: {clean_host} -> {sorted(set(a_records) & set(target_a_records))}",
        )

    return DomainVerifyResponse(
        host=clean_host,
        expected_cname_target=target,
        verified=False,
        cname_records=cname_records,
        a_records=a_records,
        target_a_records=target_a_records,
        message=(
            f"DNS kaydı henüz eşleşmedi. Lütfen DNS panelinizde şu CNAME kaydını ekleyin: "
            f"{clean_host} -> {target}"
        ),
    )
