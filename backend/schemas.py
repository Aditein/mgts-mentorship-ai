from datetime import datetime
from typing import Annotated, Literal
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, StringConstraints, model_validator

Engine = Literal['offline_rules','openai_compatible','ollama_local','gigachat']
Role = Literal['intern','mentor']
Status = Literal['risk','watch','ok','growth','insufficient_data']
Cause = Literal['overqualified_boredom','overload_burnout','no_feedback','skill_gap','none']
Alignment = Literal['aligned','blind_spot','direct_conflict']
Intent = Literal['stay','uncertain','leave']
Score = Annotated[float, Field(ge=1, le=5)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32000)]
Index = Annotated[int, Field(ge=0, le=239)]


class Model(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class Thresholds(Model):
    gap_warn: float = Field(.8, gt=0, le=4)
    gap_risk: float = Field(1.2, gt=0, le=4)
    decline_drop: float = Field(.4, gt=0, le=4)
    dry_drop_pct: float = Field(55, gt=0, le=100)
    low_score: Score = 3.5

    @model_validator(mode='after')
    def ordered(self):
        if self.gap_warn > self.gap_risk:
            raise ValueError('gap_warn превышает gap_risk')
        return self


class Settings(Model):
    engine_mode: Engine = 'offline_rules'
    llm_base_url: str = ''
    llm_model: str = ''
    gigachat_model: Text = 'GigaChat-2'
    gigachat_scope: Text = 'GIGACHAT_API_PERS'
    has_gigachat_key: bool = False
    has_api_key: bool = False
    ollama_url: str = 'http://127.0.0.1:11434/v1'
    ollama_model: str = 'qwen2.5:7b-instruct'
    pii_names: bool = True
    pii_phones: bool = True
    pii_emails: bool = True
    pii_dob: bool = True
    thresholds: Thresholds = Field(default_factory=Thresholds)


class SettingsUpdate(Settings):
    gigachat_auth_key: str = Field('', repr=False)
    llm_api_key: str = Field('', repr=False)
    # Merge a patch with the persisted values before checking the two gap thresholds.
    thresholds: dict[Literal['gap_warn','gap_risk','decline_drop','dry_drop_pct','low_score'],float] = Field(default_factory=dict)


class Avatar(Model):
    g: Literal['f','m'] = 'm'
    v: int = Field(0, ge=0)


class Entry(Model):
    s: Score | None = None
    t: str = Field('', max_length=64000)
    t_scrubbed: str = ''
    pii_hits: int = Field(0, ge=0)
    subscores: dict[str,Score] | None = None
    text_fields: dict[str,Annotated[str,Field(max_length=64000)]] = Field(default_factory=dict)
    submitted_at: datetime | None = None
    survey_open_at: datetime | None = None
    source: str = 'batch'


class Month(Model):
    month_index: Index | None = None
    month_label: str = ''
    i: Entry | None = None
    m: Entry | None = None


class PairInput(Model):
    id: str = 'batch'
    mentorId: str = ''
    dept: str = ''
    kind: str = ''
    intern: Avatar = Field(default_factory=Avatar)
    mentor: Avatar = Field(default_factory=Avatar)
    months: list[Month] = Field(max_length=240)
    notes: list[dict] = Field(default_factory=list)
    meetings: list[dict] = Field(default_factory=list)
    surveys: list[dict] = Field(default_factory=list)

    @model_validator(mode='after')
    def unique_months(self):
        indices = [m.month_index if m.month_index is not None else k for k,m in enumerate(self.months)]
        if len(set(indices)) != len(indices):
            raise ValueError('Повторный номер месяца')
        return self


class Quote(Model):
    role: Role
    month: str
    text: Text
    verified: Literal[True]


class Parameter(Model):
    id: Annotated[str,Field(pattern=r'^[PL][1-6]$')]
    layer: Literal['code','llm']
    title: str
    status: Status
    value_text: str
    summary: str
    quote: str | None = None
    quote_role: Role | None = None
    quote_verified: bool = True
    hr_action: str
    reason: str | None = None


class Signal(Model):
    key: str
    label: str
    short: str


class Completeness(Model):
    both: int
    intern_only: int
    mentor_only: int
    none: int


class Analysis(Model):
    status: Literal['risk','watch','ok','growth']
    risk_score: Annotated[int, Field(ge=0, le=100)]
    primary_signal: Signal
    cause: Cause
    cause_label: str
    pair_alignment: Alignment
    retention_intent: Intent
    offer_readiness: Literal['ready','developing','not_ready','insufficient_data']
    last_intern_score: Score | None
    last_mentor_score: Score | None
    gap: float | None
    avg_intern: float | None
    avg_mentor: float | None
    pii_total_redacted: int
    completeness: Completeness
    lead_time_months: int | None = None
    sentiment_series: list[Annotated[float, Field(ge=-1,le=1)] | None]
    summary: str
    hr_action: str
    hr_questions: list[str] = Field(min_length=2,max_length=3)
    quotes: list[Quote]
    parameters: list[Parameter] = Field(min_length=12,max_length=12)
    engine_mode: Engine
    model_name: str
    processing_ms: float
    data_warnings: list[str]
    monthly_traffic_light: list[dict] = Field(default_factory=list)
    episodes: list[dict] = Field(default_factory=list)
    evidence_basis: dict = Field(default_factory=dict)
    item_analysis: dict = Field(default_factory=dict)
    probable_diagnosis: dict = Field(default_factory=dict)
    trend_vector: dict = Field(default_factory=dict)


class PairRecord(PairInput):
    notes: list[dict]
    meetings: list[dict]
    surveys: list[dict]
    analysis: Analysis


class Webhook(Model):
    pair_id: Text
    role: Role
    month_index: Index | None = None
    month_label: str = ''
    dept: str = ''
    mentor_id: str = ''
    score: Score | None = None
    subscores: dict[str,Score] | None = None
    text_fields: dict[str,Annotated[str,Field(max_length=64000)]] = Field(default_factory=dict)
    comment: str = Field('',max_length=64000)
    submitted_at: datetime | None = None
    survey_open_at: datetime | None = None
    source: str = 'web_form'
    submission_id: Text | None = None

    @model_validator(mode='after')
    def has_period(self):
        if self.month_index is None and not self.month_label.strip():
            raise ValueError('Передайте month_index или month_label')
        if sum(len(text)+1 for text in self.text_fields.values())>64001:
            raise ValueError('Суммарная длина текстовых полей превышает 64 000 символов')
        return self


class Reanalyze(Model):
    engine_mode: Engine | None = None


class Case(Model):
    case_id: str
    pair: PairInput | PairRecord


class Batch(Reanalyze):
    cases: list[Case] = Field(max_length=500)


class PiiInput(Model):
    text: str = Field(max_length=64000)


class Chat(Model):
    question: Text


class Note(Model):
    text: Text


class Meeting(Model):
    date: Text
    time: str = ''
    dur: int = Field(30,ge=1,le=1440,validation_alias=AliasChoices('dur','duration','duration_minutes'))
    withMentor: bool = Field(False,validation_alias=AliasChoices('withMentor','with_mentor'))
    agenda: str = ''


class Survey(Model):
    qs: list[Text] = Field(min_length=1,max_length=30,validation_alias=AliasChoices('qs','questions'))
    group: str = 'custom'
    link: str = ''


class Reply(Model):
    answers: list[str] = Field(min_length=1,max_length=30)


class Dashboard(Model):
    dataset_source: Literal['seed','excel']
    months_short: list[str]
    engine_mode: Engine
    model_name: str
    processing_ms: float
    summary: dict[str,int | float | None]
    pairs: list[PairRecord]


class WebhookResult(Model):
    accepted: bool
    duplicate: bool
    conflict: bool
    warnings: list[str] = Field(default_factory=list)
    pii_redacted: int
    scrubbed_comment: str
    pipeline_ms: dict[str,float]
    pair: PairRecord


class ImportResult(Model):
    ok: bool
    pairs_loaded: int
    rows_intern: int
    rows_mentor: int
    detected_columns: dict[str,dict]
    warnings: list[str]
    processing_ms: float
    pairs: list[PairRecord]


class BatchResult(Model):
    case_id: str
    analysis: Analysis


class BatchResponse(Model):
    engine_mode: Engine
    total_ms: float
    results: list[BatchResult]


class Health(Model):
    ok: bool
    engine_mode: Engine
    model_name: str
    pairs_count: int
    dataset_source: Literal['seed','excel']


class DocumentResult(Model):
    ok: bool
    filename: str
    intern_questions: list[str]
    mentor_questions: list[str]
    raw_paragraphs_count: int


class ResetResult(Model):
    ok: bool
    pairs_count: int


class ChatResult(Model):
    answer: str
    quotes: list[Quote]
    engine_mode: Engine
    processing_ms: float


class Redaction(Model):
    type: Literal['name','dob','phone','email','contact']
    count: int


class PiiResult(Model):
    scrubbed: str
    hits: int
    details: list[Redaction]


class Event(Model):
    id: int
    timestamp: datetime
    type: str
    message: str
    processing_ms: float
    details: dict


class Events(Model):
    events: list[Event] = Field(max_length=50)


class DatasetVersion(Model):
    revision: int
    updated_at: datetime
    pairs_count: int
    last_event: Event


SurveyState = Literal['both','intern_only','mentor_only','missing']


class SurveyPeriod(Model):
    month_index: Index
    month_label: str


class SurveyStatus(SurveyPeriod):
    intern: bool
    mentor: bool
    state: SurveyState


class SurveyPairStatus(Model):
    pair_id: str
    mentor_id: str
    dept: str
    periods: list[SurveyStatus]


class SurveyPeriodSummary(SurveyPeriod):
    pairs_count: int
    intern_submitted: int
    mentor_submitted: int
    both: int
    intern_only: int
    mentor_only: int
    missing: int


class SurveyMatrix(Model):
    max_period: Annotated[int,Field(ge=0,le=240)]
    periods: list[SurveyPeriod]
    pairs: list[SurveyPairStatus]
    summary: SurveyPeriodSummary | None


# ---------- Contextual Overview (/api/overview — strictly additive) ----------
ContextFlag = Literal['ok', 'watch', 'insufficient_data']
AttributionLevel = Literal['ok', 'pair', 'mentor', 'department', 'system_month']


class OverviewKPI(Model):
    key: str
    label: str
    value: float | None
    display: str
    unit: str
    tone: Literal['ok', 'warn', 'risk', 'accent']
    badge: str
    sub: str
    spark: list[float | None]
    filter_key: str


class RadarAxis(Model):
    key: str
    label: str
    value: float | None
    count: int
    total: int


class RadarBlock(Model):
    title: str
    subtitle: str
    current_label: str
    baseline_label: str
    current: list[RadarAxis]
    baseline: list[RadarAxis]


class AspectRadarAxis(Model):
    key: str
    label: str
    intern: float | None
    mentor: float | None
    count: int


class AspectRadarBlock(Model):
    mode: Literal['subscores', 'monthly_scores']
    title: str
    axes: list[AspectRadarAxis]


class MonthlySignalRow(Model):
    month_index: int
    month_label: str
    total_pairs: int
    p1: int
    p3: int
    p4_p5: int
    p6: int
    coverage_pct: float | None
    session_month: bool


class CauseBreakdownRow(Model):
    key: str
    label: str
    risk: int
    watch: int
    total: int
    pair_ids: list[str]


class MonthWave(Model):
    month_index: int
    month_label: str
    family: str
    count: int
    total: int
    share: float
    departments_affected: int
    short_history: bool
    message: str


class DeptContext(Model):
    dept: str
    n: int
    risk: int
    watch: int
    ok: int
    raw_rate: float
    shrunk_rate: float
    p_value: float | None
    p_holm: float | None
    flag: ContextFlag
    small_cohort_mode: bool = False
    shared_cause: str | None
    avg_intern: float | None
    avg_mentor: float | None
    pair_ids: list[str]


class MentorSummary(Model):
    total_mentors: int
    eligible_mentors: int
    flagged_mentors: int
    max_load: int
    note: str


class FocusGroup(Model):
    key: str
    title: str
    count: int
    why: str
    level: AttributionLevel
    pair_ids: list[str]


class ProgramRec(Model):
    key: str
    title: str
    detail: str
    action_label: str
    filter_key: str
    pair_ids: list[str]


class PairContext(Model):
    phase: int | None
    z_phase: float | None
    below_cohort: bool
    session_flag: bool
    quiet_disengagement: bool
    quiet_signals: list[str]
    level: AttributionLevel
    level_label: str
    note: str


class OverviewResponse(Model):
    dataset_source: Literal['seed', 'excel']
    engine_mode: Engine
    model_name: str
    total_pairs: int
    active_dept: str | None
    months_short: list[str]
    headline: str
    kpis: list[OverviewKPI] = Field(min_length=4, max_length=4)
    radar_code: RadarBlock
    radar_semantic: RadarBlock
    radar_aspects: AspectRadarBlock
    monthly_signals: list[MonthlySignalRow]
    cause_breakdown: list[CauseBreakdownRow]
    waves: list[MonthWave]
    departments: list[DeptContext]
    mentor_summary: MentorSummary
    focus_groups: list[FocusGroup]
    recommendations: list[ProgramRec]
    pair_context: dict[str, PairContext]
    survey_matrix: SurveyMatrix
    program_traffic_light: dict = Field(default_factory=dict)
    small_cohort_mode: bool = False
    processing_ms: float


