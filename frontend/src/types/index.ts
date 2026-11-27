// User types
export interface User {
    id: number;
    username: string;
    email: string;
    full_name: string | null;
    role: 'admin' | 'staff' | 'researcher';
    is_active: boolean;
    created_at?: string;
    departments?: { id: number; name: string }[];
    /** When an invite email was last sent to this account, if ever. */
    invited_at?: string | null;
    /** The account stops working after this moment (support accounts). docs/design/regional-operations.md */
    expires_at?: string | null;
}

/** What happened to the invite email when an account was created or an
 *  invite resent. "queue_failed": the account is saved, but the background
 *  worker could not be reached, so nothing was sent. */
export type InviteOutcome = 'queued' | 'skipped_email_off' | 'not_requested' | 'queue_failed';

export interface UserCreate {
    username: string;
    email: string;
    full_name?: string;
    role: 'admin' | 'staff' | 'researcher';
    password?: string;
    department_ids?: number[];
    /** Email the new account an invitation to sign in. Defaults to true on the server. */
    send_invite?: boolean;
    /** Optional end date: sign-in is refused after it. */
    expires_at?: string | null;
}

/** Everything an admin can change about an existing staff member.
 *
 * Username is deliberately absent: it is the identity the audit log and the
 * identity provider key off, so renaming it would orphan history rather than
 * correct it. Password has its own reset endpoint.
 *
 * Every field is optional and only what is sent gets changed, so editing a
 * phone number cannot accidentally blank a role. */
export interface UserUpdate {
    email?: string;
    full_name?: string;
    role?: 'admin' | 'staff' | 'researcher';
    is_active?: boolean;
    phone?: string;
    department_ids?: number[];
    /** null clears the end date. */
    expires_at?: string | null;
}

// Department types
export interface Department {
    id: number;
    name: string;
    description: string | null;
    routing_email: string | null;
    is_active: boolean;
}

// Custom Question types
export interface CustomQuestion {
    id: string;           // UUID for tracking
    label: string;        // Question text
    type: 'text' | 'textarea' | 'select' | 'radio' | 'checkbox' | 'number' | 'date' | 'yes_no';
    options?: string[];   // For select/radio/checkbox types
    required: boolean;
    placeholder?: string;
}

// Service types
/** A third-party agency as the routing modal stores it: contact details flat on
 *  the entry, plus the roads and message that belong to that agency alone. */
export interface RoutingContact {
    name?: string;
    phone?: string;
    email?: string;
    url?: string;
    message?: string;
    /** Raw comma-separated text as the clerk types it. */
    road_list?: string;
    roads?: string[];
}

/** Whether a category asks residents for a location. `hidden` means no map on
 *  the form, and the server drops a location sent anyway. */
export type LocationMode = 'required' | 'optional' | 'hidden';

/** Regional front door only: a category finished on another system's own
 *  report form (SeeClickFix), embedded as the last step. Towns never send it. */
export interface ExternalForm {
    /** The embeddable form, with `{lat}` and `{lng}` to fill from the pin. */
    url_template: string;
    /** The same form as a full page, for "Open in new tab". */
    open_url_template?: string;
    provider_name?: string;
}

export interface ServiceDefinition {
    id: number;
    service_code: string;
    service_name: string;
    description: string | null;
    icon: string;
    is_active: boolean;
    display_order: number;
    /** Optional SLA target in hours from submission to closure. null = no SLA. */
    sla_hours?: number | null;
    location_mode?: LocationMode;
    /** Every report in this category is kept off the public map and list. */
    hidden_from_public?: boolean;
    departments: Department[];
    /** Regional front door only: the agency that handles this category at the
     *  chosen spot. Towns never send it. */
    handled_by?: { id: string | null; name: string; color?: string | null; seal_url?: string | null };
    /** A regional front door may also send 'external_form' (see ExternalForm,
     *  isExternalFormService); towns never do, so the union stays theirs. */
    routing_mode?: 'township' | 'third_party' | 'road_based';
    routing_config?: {
        // External form mode (regional front door only)
        external_form?: ExternalForm;
        // Township mode
        route_to?: 'all_staff' | 'specific_staff';
        staff_ids?: number[];
        // Third party mode
        message?: string;
        third_party_name?: string;
        contacts?: RoutingContact[];
        // Road-based mode
        /** Who handles a road no rule names: 'township' for the municipality,
         *  or a configured agency's name. The old literal 'third_party' is
         *  still read for configs saved before agencies were named, and
         *  resolves only when exactly one agency exists. */
        default_handler?: string;
        exclusion_list?: string[];
        inclusion_list?: string[];
        third_party_message?: string;
        /** One entry per agency card in the routing modal. Each owns its own
         *  roads, message and contact details -- reading them as a single
         *  flattened list is what showed a resident every agency at once. */
        third_party_contacts?: RoutingContact[];
        /** Stretches a clerk switched off, keyed to the road publisher's own
         *  feature ids so a data refresh cannot orphan the corrections. */
        excluded_segments?: string[];
        /** How far from a centreline still counts as being on that road. */
        corridor_metres?: number;
        /** Partial coverage per stretch, as fractions of its length. Survives a
         *  data refresh that re-draws the line, where a point would not. */
        segment_trims?: Record<string, { start: number; end: number }>;
        // Custom questions (applies to all modes)
        custom_questions?: CustomQuestion[];
    };
    /** null on an update clears the category's department. */
    assigned_department_id?: number | null;
    assigned_department?: Department;
}

export interface ServiceCreate {
    service_code: string;
    service_name: string;
    description?: string;
    icon?: string;
    department_ids?: number[];
    routing_mode?: string;
    routing_config?: Record<string, any>;
    assigned_department_id?: number;
    location_mode?: LocationMode;
}

/** One row of the resident-history card or a resident search: the minimum a
 *  clerk needs to recognise a report and open it. Never another report's
 *  description, address or contact details. */
export interface ResidentHistoryItem {
    service_request_id: string;
    service_name: string | null;
    status: string | null;
    requested_datetime: string | null;
}

export interface ResidentHistory {
    matched_by: 'email' | 'phone' | 'email or phone' | null;
    total: number;
    reports: ResidentHistoryItem[];
}

export interface ResidentSearchResult {
    searched_by: 'email' | 'phone' | 'name';
    total: number;
    reports: ResidentHistoryItem[];
}

// Service Request types
export type RequestStatus = 'open' | 'in_progress' | 'closed';
export type ClosedSubstatus = 'no_action' | 'resolved' | 'third_party';
export type CommentVisibility = 'internal' | 'external';

export interface ServiceRequest {
    id: number;
    service_request_id: string;
    service_code: string;
    service_name: string;
    description: string;
    status: RequestStatus;
    priority: number;
    address: string | null;
    lat: number | null;
    long: number | null;
    requested_datetime: string;
    updated_datetime: string | null;
    source: string;
    /** Set by the content screen (profanity etc.), with flag_reason. Not a hold. */
    flagged: boolean;
    /** Admin-placed legal hold: exempt from the retention policy. */
    legal_hold?: boolean;
    /** The language the resident asked for; notifications go out in it. */
    preferred_language?: string | null;
    /** false = unlisted: hidden from public feeds/APIs (staff always see it).
     *  The RESIDENT's choice, made at submission. Staff never write it. */
    is_public?: boolean;
    /** true = staff took this off the public tracker and map. The report stays:
     *  the tracking link works, staff see it, research exports include it. */
    public_archived?: boolean;
    // Assignment
    assigned_department_id: number | null;
    assigned_to: string | null;
    // Closed sub-status
    closed_substatus: ClosedSubstatus | null;
    // Soft delete
    deleted_at: string | null;
    deleted_by: string | null;
    custom_fields?: Record<string, string | string[]>;
    // AI Analysis (optional, for sorting purposes - priority_score is in ai_analysis)
    ai_analysis?: Record<string, unknown> | null;
    manual_priority_score?: number | null;
    /** How many photos on this report are held out of media_urls waiting for a
     *  staff decision. A count, not the photos: those are unredacted and stay
     *  on ServiceRequestDetail. Present on the staff list so the queue can be
     *  found without opening every report one at a time, and echoed by the
     *  create response so the resident can be told at submission. */
    photos_pending_review?: number;
}

// Public-facing request (no personal information)
export interface PublicServiceRequest {
    service_request_id: string;
    service_code: string;
    service_name: string;
    description: string;
    status: RequestStatus;
    address: string | null;
    lat: number | null;
    long: number | null;
    requested_datetime: string;
    updated_datetime: string | null;
    closed_substatus: ClosedSubstatus | null;
    media_urls: string[];  // Array of photo URLs
    photo_count?: number;  // Number of photos (from list response)
    /** Photos withheld from every public surface until a staff member checks
     *  them. A count only — the photos are unredacted and never public. */
    photos_pending_review?: number;
    completion_message: string | null;
    completion_photo_url: string | null;
    assigned_to: string | null;
    assigned_department_name: string | null;
    /** The town that has the request. Only a front door that merges several
     *  towns' lists sends it; a town's own list never does. */
    agency_name?: string | null;
    /** Front door only: the request lives on another system (SeeClickFix);
     *  comments are made there. */
    external_url?: string | null;
}

/** A photo the redactor could not clear, waiting on a staff decision. */
export interface PendingReviewPhoto {
    media: string;
    /** provider-error | error | no-detector | blur-failed */
    reason?: string;
}

export interface ServiceRequestDetail extends ServiceRequest {
    /** Due time under the category's SLA, and where it stands. Absent with no SLA. */
    sla_due_datetime?: string | null;
    sla_state?: 'on_track' | 'at_risk' | 'overdue' | 'met' | 'breached' | null;
    /** Context-layer features (parcel, zone) the report fell inside, snapshotted
     *  at intake with each layer's staff allowlist. Staff detail only. */
    gis_context?: {
        layer_id: number;
        layer_name: string;
        feature_id: number;
        feature_key: string;
        label: string;
        properties: Record<string, unknown>;
    }[] | null;
    first_name: string | null;
    last_name: string | null;
    email: string;
    phone: string | null;
    media_urls: string[];  // Array of photo URLs
    /** Transfers between agencies, when there are any. docs/design/regional-transfers.md */
    transfers?: RequestTransfer[];
    /** Photos held back from every public surface because the face and plate
     *  blur could not be completed — a detector timeout or outage. Unredacted,
     *  staff-only, and published only if a staff member releases one. */
    media_pending_review?: PendingReviewPhoto[];
    /** Platforms this request exists in. Empty means the work-order
     *  refresh has nothing to pull, so the button is not offered. */
    external_links?: string[];
    ai_analysis: Record<string, unknown> | null;
    flag_reason: string | null;
    staff_notes: string | null;
    assigned_department_id: number | null;
    assigned_department: Department | null;  // Full department info
    assigned_to: string | null;
    closed_datetime: string | null;
    // Completion fields
    completion_message: string | null;
    completion_photo_url: string | null;
    delete_justification: string | null;
    // Vertex AI Analysis (priority_score is in ai_analysis JSON only)
    ai_summary: string | null;
    ai_classification: string | null;
    manual_priority_score: number | null;  // Human-approved priority
    ai_analyzed_at: string | null;
}

export interface RequestComment {
    id: number;
    // Absent on the public tracker's copy: both are internal identifiers the
    // unauthenticated comments route no longer emits (open311.py,
    // PublicRequestCommentResponse). Present on the staff endpoint.
    service_request_id?: number;
    user_id?: number | null;
    // Stated by the public route, which cannot expose user_id for the client
    // to infer authorship from. Absent on the staff endpoint, where
    // commentActor still derives it. See commentUI.tsx.
    author_type?: 'staff' | 'resident' | 'integration';
    username: string;
    content: string;
    visibility: CommentVisibility;
    created_at: string | null;
    updated_at: string | null;
}

// Audit Log Entry for tracking all changes to requests
export interface AuditLogEntry {
    id: number;
    service_request_id: number;
    action: 'submitted' | 'status_change' | 'department_assigned' | 'staff_assigned' | 'comment_added' | 'legal_hold' | 'public_archive' | 'deleted' | 'restored' | 'priority_accepted' | 'priority_changed' | 'ai_analyzed';
    old_value: string | null;
    new_value: string | null;
    actor_type: 'resident' | 'staff' | 'admin' | 'integration' | 'system';
    actor_name: string | null;
    created_at: string | null;
    extra_data: {
        substatus?: string;
        completion_message?: string;
        tagged_users?: string[];
        tagged_departments?: string[];
        photo_ai_markers?: unknown[];
        [key: string]: unknown;
    } | null;
}

export interface ServiceRequestCreate {
    service_code: string;
    description: string;
    address?: string;
    lat?: number;
    long?: number;
    first_name?: string;
    last_name?: string;
    email: string;
    phone?: string;
    preferred_language?: string;  // ISO 639-1 language code (e.g. 'en', 'es', 'hi')
    media_urls?: string[];  // Up to 3 photo URLs/base64
    matched_asset?: {
        layer_name: string;
        layer_id: number;
        asset_id?: string;
        asset_type?: string;
        properties: Record<string, any>;
        distance_meters?: number;
    };
    custom_fields?: Record<string, string | string[]>;
    /** false = unlisted: excluded from public feeds/APIs, still viewable by direct link. */
    is_public?: boolean;
}


export interface ManualIntakeCreate {
    service_code: string;
    description: string;
    address?: string;
    lat?: number;
    long?: number;
    first_name?: string;
    last_name?: string;
    email?: string;
    phone?: string;
    preferred_language?: string;
    media_urls?: string[];
    /** Photos the content screen flagged; held for staff review, not published. */
    media_flagged?: string[];
    matched_asset?: Record<string, any> | null;
    custom_fields?: Record<string, string | string[]>;
    /** false = unlisted: excluded from public feeds/APIs, still viewable by direct link. */
    is_public?: boolean;
    /** Staff may knowingly log a report on a road another agency maintains. */
    override_jurisdiction?: boolean;
    source: 'phone' | 'walk_in' | 'email' | 'other';
    /** Staff choices at intake. Left out, each falls back to what a resident
     *  submission gets: category routing, AI triage, no note. */
    assigned_department_id?: number;
    assigned_to?: string;
    /** 1-10, the same scale as every other priority edit. */
    manual_priority_score?: number;
    staff_notes?: string;
    /** Email the caller a confirmation. Only ever sent to a real address. */
    send_confirmation?: boolean;
}

// System Settings types
export interface SocialLink {
    platform: string;  // website, facebook, instagram, youtube, twitter, linkedin, tiktok, nextdoor
    url: string;
    icon: string;      // Lucide icon name
}

export interface SystemSettings {
    id: number;
    township_name: string;
    logo_url: string | null;
    favicon_url: string | null;
    hero_text: string;
    primary_color: string;
    /* Product features with nothing to configure.
     *
     * `ai_analysis`, `sms_alerts` and `email_notifications` were here too, and
     * were the second (for email and SMS, third) place the same capability
     * could be switched. They are `capability_switches` on the server now --
     * see backend/app/services/capability_switches.py for which belongs where. */
    modules: {
        research_portal?: boolean;
        unlisted_reports?: boolean;
        /** The optional one-question platform-feedback module. Off unless the
         *  town says otherwise; the server 404s the endpoints when it is off,
         *  so this flag only decides whether the UI is drawn. */
        platform_feedback?: boolean;
        /** Staff see a resident's other reports and can search by resident
         *  email or full name. Off by default; the server 404s the endpoints
         *  when it is off and audits every lookup when it is on. */
        resident_history?: boolean;
    };
    /** Where "want to tell us more?" points when platform_feedback is on.
     *  null/'' means no such line is rendered — a dead mailto is worse than
     *  no offer. Longer feedback goes to a mailbox rather than into the town's
     *  database on purpose; see components/PlatformFeedback.tsx. */
    platform_feedback_email?: string | null;
    /* Per-pack research export switches: {pack_id: bool}. An absent key means
     * the pack's own server-side default (analytical packs on; sentiment and
     * moderation off). Enforced at row build on the server — this is display
     * and editing state only. */
    research_packs?: Record<string, boolean> | null;
    social_links?: SocialLink[];
    privacy_policy?: string | null;  // Custom privacy policy (Markdown)
    terms_of_service?: string | null;  // Custom terms of service (Markdown)
    accessibility_statement?: string | null;  // Custom accessibility statement
    /** Days a CLOSED report stays on the public tracker and map. null means
     *  everything stays listed. Applied at read time on the server, so changing
     *  it is retroactive in both directions. */
    public_archive_days?: number | null;
    updated_at: string | null;
    /** Location-first portal: the resident picks the spot before the problem.
     *  Only a regional front door (hub/) turns this on; a town never does. */
    location_first?: boolean;
}

/** One town's outline on a regional front door's location map. */
export interface RegionOutline {
    id?: string;
    name: string;
    /** #rrggbb */
    color: string;
    /** GeoJSON Feature, FeatureCollection or geometry. */
    geojson: object;
    /** A thin unfilled line: a place shown for orientation only. */
    muted?: boolean;
}

/** Where a spot falls, from a regional front door (GET /api/resolve-location). */
export interface LocationResolution {
    status: 'member' | 'non_member' | 'outside';
    /** Changes when the spot moves into a different town. */
    key: string;
    place: { id: string | null; name: string; color: string | null; seal_url: string | null; phone?: string | null; url?: string | null } | null;
    /** For a town outside the service: who to contact instead. */
    notice: {
        jurisdiction: string | null;
        message: string;
        message_is_default?: boolean;
        contacts: { name?: string | null; phone?: string | null; email?: string | null; url?: string | null }[];
    } | null;
}

// System Secret types
export interface SystemSecret {
    id: number;
    key_name: string;
    key_value?: string;  // Only returned for some secrets (not sensitive ones)
    description: string | null;
    is_configured: boolean;
    /** The deployment's host supplied this credential rather than the town.
     *  The town can still save its own value over it, which takes the key off
     *  the host's list. Absent/false on a standalone install. */
    host_provided?: boolean;
}

// Statistics types
export interface Statistics {
    total_requests: number;
    open_requests: number;
    in_progress_requests: number;
    closed_requests: number;
    requests_by_category: Record<string, number>;
    requests_by_status: Record<string, number>;
    recent_requests: ServiceRequest[];
}

export interface HeatmapPoint {
    lat: number;
    lng: number;
    weight: number;
}

export interface HeatmapData {
    report_points: HeatmapPoint[];
    reporter_points: HeatmapPoint[];
    total_reports: number;
    /** Distinct identified reporters (keyed email fingerprint); null = unknown. */
    total_unique_reporters: number | null;
    /** Reports attributable to an identified reporter: the average's numerator. */
    identified_reports?: number | null;
    /** Reports with no attributable reporter (no email, placeholder, scrubbed). */
    anonymous_reports?: number | null;
    /** False when the town keeps no reporter fingerprints (Resident history off). */
    reporter_identity_available?: boolean;
}

export interface HotspotData {
    lat: number;
    lng: number;
    count: number;
    cluster_id: number;
    sample_address?: string;  // Representative address for the cluster
    top_categories?: string[];  // Most common issue types in cluster
    unique_reporters?: number | null;  // Distinct identified reporters; null/absent = unknown
    identified_reports?: number | null;  // Reports in the cluster with an identified reporter
    oldest_days?: number;  // Age of oldest open request in this cluster
}

export interface TrendData {
    period: string;
    open: number;
    in_progress: number;
    closed: number;
    total: number;
}

export interface DepartmentMetrics {
    name: string;
    total_requests: number;
    open_requests: number;
    avg_resolution_hours: number | null;
    resolution_rate: number;
}

export interface PredictiveInsights {
    volume_forecast_next_week: number;
    trend_direction: string;
    seasonal_peak_day: string;
    seasonal_peak_month: string;
}

export interface CostEstimate {
    category: string;
    avg_hours: number;
    estimated_cost: number;
    open_tickets: number;
    total_estimated_cost: number;
}

export interface RepeatLocation {
    address: string;
    lat: number;
    lng: number;
    request_count: number;
}

export interface AdvancedStatistics {
    // Summary counts
    total_requests: number;
    open_requests: number;
    in_progress_requests: number;
    closed_requests: number;

    // Temporal analytics
    requests_by_hour: Record<number, number>;
    requests_by_day_of_week: Record<string, number>;
    requests_by_month: Record<string, number>;
    avg_resolution_hours_by_category: Record<string, number>;

    // Geospatial analytics (PostGIS) - imperial units
    hotspots: HotspotData[];
    geographic_center: { lat: number; lng: number } | null;
    geographic_spread_miles: number | null;  // Standard deviation in miles
    total_coverage_sq_miles: number | null;  // Total area covered by requests
    avg_distance_from_center_miles: number | null;  // Average distance from center
    furthest_request_miles: number | null;  // Distance of furthest request
    requests_density_by_zone: Record<string, number>;

    // Department analytics
    department_metrics: DepartmentMetrics[];
    top_staff_by_resolutions: Record<string, number>;

    // Performance metrics
    avg_resolution_hours: number | null;
    avg_first_response_hours: number | null;
    backlog_by_age: Record<string, number>;
    resolution_rate: number;

    // Infrastructure-focused metrics
    backlog_by_priority: Record<number, number>;
    workload_by_staff: Record<string, number>;
    open_by_age_sla: Record<string, number>;

    // Predictive & Government Analytics
    predictive_insights: PredictiveInsights;
    cost_estimates: CostEstimate[];
    avg_response_time_hours: number | null;
    repeat_locations: RepeatLocation[];
    aging_high_priority_count: number;

    // Category analytics
    requests_by_category: Record<string, number>;
    flagged_count: number;

    // Trends
    weekly_trend: TrendData[];
    monthly_trend: TrendData[];

    // Cache info
    cached_at: string | null;
}

/** Aggregate answers to the platform-feedback question. Counts, never rows —
 *  there are no individual records to show, by design.
 *
 *  No mean: the five options are ordered but not evenly spaced, so averaging
 *  them would invent a measurement. `net_easier_percent` (share saying easier
 *  minus share saying harder) is the honest single number.
 *
 *  `responses_by_month` uses the same "YYYY-MM" keys as
 *  AdvancedStatistics.requests_by_month so it renders like the other trends. */
export interface PlatformFeedbackStatistics {
    total_responses: number;
    counts: Record<string, number>;
    percentages: Record<string, number>;
    net_easier_percent: number;
    responses_by_month: Record<string, number>;
}

// Auth types
export interface LoginCredentials {
    username: string;
    password: string;
}

export interface AuthToken {
    access_token: string;
    token_type: string;
}

export interface AuthState {
    user: User | null;
    token: string | null;
    isAuthenticated: boolean;
    isLoading: boolean;
}


/** One connector's live state.
 *
 * `status` has four values and the important one is "unknown": nothing has
 * called this connector, so we do not know it works. Rendering that as either
 * green or red is how a revoked key keeps a healthy badge, so the UI has to
 * carry the distinction the backend went to the trouble of making.
 */
export interface ConnectorHealth {
    connector: string;
    provider: string | null;
    status: 'working' | 'failing' | 'down' | 'stale' | 'unknown';
    summary: string;
    last_success_at: string | null;
    last_error_at: string | null;
    last_error: string | null;
    consecutive_failures: number;
    total_successes: number;
    total_failures: number;
    /** When alert emails for this connector resume. Null means nobody has
     *  muted it. The badge is never affected -- a mute that hid the problem as
     *  well as the email would be indistinguishable from broken alerting. */
    alerts_muted_until?: string | null;
    /** What the last check said, either way. A card that knows only *when* it
     *  was checked cannot say what it found. */
    last_result?: string | null;
    /** False when this provider cannot be checked from here at all. Stored, so
     *  the answer survives the session that produced it -- otherwise the card
     *  reverts to "not checked yet" and invites another press of a button that
     *  can never succeed. */
    verifiable?: boolean | null;
}

export interface ConnectorHealthReport {
    connectors: ConnectorHealth[];
    needs_attention: string[];
}


/** A browser crash, as the admin console shows it.
 *
 * `occurrences` matters: identical crashes collapse onto one row, so a render
 * loop reads as "seen 400 times" rather than burying every other fault under
 * 400 identical entries. */
export interface ClientErrorEntry {
    id: number;
    kind: string;
    message: string;
    stack: string | null;
    component_stack: string | null;
    url: string | null;
    occurrences: number;
    first_seen_at: string | null;
    last_seen_at: string | null;
}


// ============ Regional console (REGIONAL_ROLE=host) ============
// Shapes from docs/design/regional-console.md.

/** `regional_role` on GET /api/system/config. Absent means standalone. */
export type RegionalRole = 'standalone' | 'member' | 'host';

export type RegionalMemberKind = 'member' | 'non_member' | 'agency';

export interface RegionalMember {
    id: number;
    slug: string;
    kind: RegionalMemberKind;
    display_name: string;
    municipality: string | null;
    is_host_agency: boolean;
    base_url: string | null;
    public_url: string | null;
    color: string;
    phone: string | null;
    email: string | null;
    website: string | null;
    note: string | null;
    /** non_member only: the municipality's own reporting tool. */
    tool_name?: string | null;
    tool_url?: string | null;
    aliases: string[];
    road_categories: string[];
    seal_url: string | null;
    /** Read-only. The key itself is write-only. */
    has_api_key: boolean;
    /** Read-only: a link token is issued (member kind). docs/design/regional-transfers.md */
    has_link_token?: boolean;
    /** member kind only: the other system the town runs; null = Pinpoint. */
    system?: RegionalMemberSystem | null;
    /** Read-only. Null = not hosted by this host. docs/design/regional-operations.md Part 2 */
    hosting?: RegionalHosting | null;
    sort_order: number;
    created_at: string | null;
    updated_at: string | null;
}

export type RegionalSystemProvider = 'seeclickfix';

export type RegionalHostingState = 'pending' | 'provisioning' | 'active' | 'suspended' | 'decommissioned' | 'failed';

export interface RegionalArchive {
    ref: string;
    kept_until: string;
}

/** A town this host runs: set up, suspended, retired. */
export interface RegionalHosting {
    state: RegionalHostingState;
    hostname?: string | null;
    since?: string | null;
    archive?: RegionalArchive | null;
}

/** POST /api/regional/towns */
export interface RegionalTownInput {
    display_name: string;
    slug: string;
    municipality?: string | null;
    color?: string | null;
    phone?: string | null;
    admin_email?: string | null;
    /** An existing non_member row to convert (its contacts are kept). */
    from_member_id?: number | null;
}

export interface RegionalTownCreated {
    member?: RegionalMember;
    operation?: RegionalOperation;
}

export interface RegionalMemberSystem {
    provider: RegionalSystemProvider;
    portal_url: string;
    organizations: string[];
}

/** Create/update body: everything but the server-owned fields. */
export type RegionalMemberInput = Partial<Omit<RegionalMember, 'id' | 'has_api_key' | 'has_link_token' | 'hosting' | 'created_at' | 'updated_at'>>;

export interface RegionalMemberCheck {
    /** 'external': a member on another system; nothing was called. */
    state?: 'external';
    provider?: RegionalSystemProvider;
    reachable: boolean | null;
    version: string | null;
    key: 'ok' | 'invalid' | 'missing' | null;
    sharing: boolean | null;
    checked_at: string | null;
}

export type RegionalAgreementStatus = 'draft' | 'active' | 'expired' | 'ended';

export interface RegionalAgreement {
    id: number;
    member_id: number;
    title: string;
    status: RegionalAgreementStatus;
    signed_on: string | null;
    renews_on: string | null;
    notes: string | null;
    has_document: boolean;
    document_name: string | null;
    /** The member's display name, when the server includes it. */
    member_name?: string | null;
    updated_by: string | null;
    updated_at: string | null;
}

export type RegionalAgreementInput = Partial<Pick<RegionalAgreement,
    'member_id' | 'title' | 'status' | 'signed_on' | 'renews_on' | 'notes'>>;

export type RegionalMapProvider = 'google' | 'esri' | 'azure' | 'apple';

export interface RegionalSettings {
    area: {
        name?: string;
        short_name?: string;
        /** [minLng, minLat, maxLng, maxLat] */
        bbox?: [number, number, number, number] | null;
        /** [lat, lng] */
        center?: [number, number] | null;
        zoom?: number | null;
        languages?: string[];
        demo_banner?: string | null;
    };
    frontdoor: {
        enabled: boolean;
        portal_member: string | null;
        map_provider: RegionalMapProvider | null;
        noindex: boolean;
    };
    road_owners: Record<string, Record<string, unknown>>;
    category_aliases: Record<string, string>;
    overview_days: number;
    /** Address a new town gets, e.g. `{slug}.example.org`. Must contain {slug}. */
    town_hostname_template?: string | null;
    /** How long a decommissioned town's archive is kept, when the server says. */
    town_archive_days?: number | null;
}

export interface RegionalHubToken {
    id: number;
    label: string | null;
    token_prefix: string;
    created_by: string | null;
    created_at: string | null;
    last_used_at: string | null;
    revoked_at: string | null;
    /** Derived from revoked_at when the server leaves it out. */
    status?: 'active' | 'revoked';
    /** Plaintext, only in the create answer, once. */
    token?: string;
}


// ============ Regional operations (host role) ============
// Shapes from docs/design/regional-operations.md.

export type RegionalOperationKind =
    'upgrade' | 'rollback' | 'restart' | 'recovery_link'
    | 'provision' | 'suspend' | 'resume' | 'decommission';

export type RegionalOperationStatus =
    'pending_approval' | 'approved' | 'running' | 'succeeded' | 'failed' | 'refused' | 'cancelled';

export interface RegionalOperationStep {
    id?: number;
    at: string | null;
    step: string;
    status: 'ok' | 'failed' | 'info' | string;
    detail: string | null;
}

export interface RegionalOperation {
    id: number;
    member_id: number;
    /** The member's display name, when the server includes it. */
    member_name?: string | null;
    kind: RegionalOperationKind;
    tag: string | null;
    reason: string | null;
    status: RegionalOperationStatus;
    requested_by: string;
    approved_by: string | null;
    claimed_at: string | null;
    lease_expires_at: string | null;
    finished_at: string | null;
    outcome: string | null;
    message: string | null;
    created_at: string | null;
    updated_at: string | null;
    steps?: RegionalOperationStep[];
    /** provision: the town's fields and hostname. Never secrets. */
    payload?: (Partial<RegionalTownInput> & { hostname?: string | null; archive?: RegionalArchive | null }) | null;
    /** decommission: where the archive is and until when it is kept. */
    archive?: RegionalArchive | null;
}

export interface RegionalOperationInput {
    member_id: number;
    kind: RegionalOperationKind;
    tag?: string | null;
    reason?: string | null;
    /** decommission: the member's display name, typed. */
    confirm?: string;
}

// ============ Transfers between agencies ============
// Shapes from docs/design/regional-transfers.md.

/** GET /api/regional/partnership (member role, admin). The token is write-only. */
export interface RegionalPartnership {
    frontdoor_url: string | null;
    has_link_token: boolean;
    sends_transfers: boolean;
    accepts_transfers: boolean;
    /** "Host may operate": upgrade, roll back and restart at the host's request.
     *  docs/design/regional-operations.md */
    host_operations?: boolean;
    /** Where a lockout-recovery link goes. Never sent to the host. */
    recovery_email?: string | null;
}

export type RegionalPartnershipUpdate = Partial<Pick<RegionalPartnership,
    'frontdoor_url' | 'sends_transfers' | 'accepts_transfers' | 'host_operations' | 'recovery_email'>>;

/** A member that accepts transfers, as the front door lists it. */
export interface TransferTarget {
    id: string;
    name: string;
}

export interface TransferTargetService {
    service_code: string;
    service_name: string;
}

export interface TransferSendInput {
    target: string;
    service_code: string;
    note?: string;
    include_contact: boolean;
}

export interface TransferResult {
    service_request_id: string;
    agency: string;
    tracking_url: string | null;
}

/** One transfer on a request's staff detail. */
export interface RequestTransfer {
    direction: 'in' | 'out';
    other_agency: string;
    other_request_id: string | null;
    other_tracking_url: string | null;
    note: string | null;
    created_at: string | null;
}
