from pydantic import BaseModel, Field


class DomainCreateRequest(BaseModel):
    host: str = Field(..., min_length=3, description="Müşteri custom domain'i (örn. go.musteri.com)")
    tenant_name: str = Field(default="", description="Müşteri / marka adı (örn. PlusClouds Startup TR)")
    default_slug: str = Field(default="", description="Ana dizin (/) açıldığında servis edilecek varsayılan kampanya slug'ı")
    verify_now: bool = Field(default=False, description="Kayıt anında DNS CNAME doğrulaması çalıştır")


class DomainUpdateRequest(BaseModel):
    tenant_name: str | None = None
    default_slug: str | None = None
    active: bool | None = None
    verified: bool | None = None


class DomainVerifyResponse(BaseModel):
    host: str
    expected_cname_target: str
    verified: bool
    matched_via: str = ""
    cname_records: list[str] = Field(default_factory=list)
    a_records: list[str] = Field(default_factory=list)
    target_a_records: list[str] = Field(default_factory=list)
    message: str = ""


class PublishPageRequest(BaseModel):
    host: str = Field(..., min_length=3, description="Yayınlanacak müşteri domain'i (örn. go.musteri.com)")
    slug: str = Field(..., min_length=1, description="Kampanya URL slug'ı (örn. startup-tr)")
    html: str = Field(..., min_length=20, description="Yayınlanacak tam HTML içeriği")
    campaign_tag: str = Field(default="", description="Kampanya etiketi")
    source_version: int = Field(default=1, description="Agent versiyon numarası")
    set_as_default: bool = Field(default=False, description="Bu slug'ı domain'in ana sayfası (/) yap")


class PublishFromAgentRequest(BaseModel):
    host: str = Field(..., min_length=3, description="Hedef müşteri domain'i (örn. go.musteri.com)")
    slug: str = Field(default="", description="Yayınlanacak URL slug (boşsa agent_slug kullanılır)")
    agent_slug: str = Field(..., min_length=1, description="Component 1 (ai-landing-page-agent) üzerindeki sayfa slug'ı")
    agent_version: int | None = Field(default=None, description="Belirli versiyon (boşsa aktif versiyon)")
    agent_url: str = Field(default="", description="Component 1 API adresi (boşsa AGENT_API_URL kullanılır)")
    agent_api_key: str = Field(default="", description="Varsa Component 1 Bearer anahtarı")
    portable: bool = Field(default=True, description="Görselleri inline base64 olarak çek")
    set_as_default: bool = Field(default=False, description="Domain ana sayfası (/) olarak ayarla")


class CachePurgeRequest(BaseModel):
    host: str = Field(..., min_length=3, description="Temizlenecek domain")
    slug: str = Field(default="", description="Boşsa o domain'deki tüm sayfalar temizlenir; doluysa sadece ilgili slug")
