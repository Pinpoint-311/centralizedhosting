<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://www.pinpoint311.org/pinpoint311_logo_dark_transparent.png">
  <source media="(prefers-color-scheme: light)" srcset="https://www.pinpoint311.org/pinpoint311_logo_light.png">
  <img alt="Pinpoint 311 — Regional & Multi-Town Hosting Stack" src="https://www.pinpoint311.org/pinpoint311_logo_light.png" width="380">
</picture>

### Multi-Town Regional Operations Console & Isolated Municipal Stack for Counties, States & COGs

[![CI](https://github.com/Pinpoint-311/centralizedhosting/actions/workflows/ci.yml/badge.svg)](https://github.com/Pinpoint-311/centralizedhosting/actions/workflows/ci.yml)
[![CodeQL](https://github.com/Pinpoint-311/centralizedhosting/actions/workflows/codeql.yml/badge.svg)](https://github.com/Pinpoint-311/centralizedhosting/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Open311 GeoReport v2](https://img.shields.io/badge/Open311-GeoReport%20v2-0f766e)](https://wiki.open311.org/GeoReport_v2/)
[![WCAG 2.1 AA](https://img.shields.io/badge/Accessibility-WCAG%202.1%20AA-4f46e5)](docs/ACCESSIBILITY.md)
[![106 Languages](https://img.shields.io/badge/Languages-106%20Supported-0284c7)](#master-list-of-all-features)
[![501(c)(3) Nonprofit](https://img.shields.io/badge/501(c)(3)-Hack%20Club%20%28EIN%2081--2908499%29-ec3750)](https://hcb.hackclub.com/pinpoint-311)

**[Website](https://pinpoint311.org) · [Live Interactive Demo](https://pinpoint311.org/demo-launcher.html) · [Executive Summary](#executive-summary) · [Features by Experience & User](#features-by-experience--user) · [Master Feature List](#master-list-of-all-features) · [Quick Start](#quick-start) · [Documentation](#documentation-index)**

</div>

---

## Executive Summary

**Pinpoint 311 Centralized & Regional Hosting (`centralizedhosting`)** is the multi-municipality deployment and control-plane stack for **counties, state technology offices, Councils of Governments (COGs), shared-service authorities, and regional civic hosts**. It combines the complete **Pinpoint 311 Municipal Platform** with a dedicated **Regional Operations Console** (`console.yourregion.gov`) that provisions, monitors, backs up, and routes traffic to dozens of independent towns from a single host or VM fleet.

Unlike multi-tenant SaaS databases that commingle municipal records behind a shared `tenant_id` column, Pinpoint 311 Regional Hosting gives **every town its own isolated Docker Compose project, its own dedicated PostgreSQL + PostGIS database, its own Redis broker, its own media volume, and its own cryptographic keys**—routed dynamically via Traefik with automated Let's Encrypt TLS certificates (`<town>.yourregion.gov`).

### At a Glance

| Dimension | What Pinpoint 311 Regional Hosting Delivers |
| :--- | :--- |
| **Who This Repo Is For** | County IT departments, state digital service teams, COGs, regional planning commissions, and shared-service authorities hosting 2 to 100+ municipalities |
| **Single-Town vs. Regional** | Single towns self-hosting one instance can use [`Pinpoint-311/Pinpoint-311`](https://github.com/Pinpoint-311/Pinpoint-311). Multi-town operators use **this repository (`Pinpoint-311/centralizedhosting`)** |
| **Hard Per-Town Isolation** | Dedicated Docker network, PostgreSQL 16 + PostGIS 3.4 database, Redis 7 instance, media storage volume, and unique `SECRET_KEY` per municipality |
| **5-Step Town Provisioning** | Launch a brand-new town in ~90 seconds from the Regional Console Wizard (Identity → US Census TIGERweb Boundary → Admin Credentials → Services → Launch) |
| **Zero-Downtime Edge Routing** | Dynamic Traefik v3 file-provider discovery routes `<slug>.yourregion.gov` (or custom municipal domains) with automatic Let's Encrypt ACME TLS certificates |
| **Full Municipal Feature Set** | Every provisioned town runs the complete Pinpoint 311 platform: Resident PWA (106 languages), Staff Triage & Work Orders, AI Vision Triage, FOIA/OPRA Redaction Studio, Research Portal, and Open311 v2 API |
| **License & Cost** | **MIT License** — $0 software cost forever; backed by a 501(c)(3) nonprofit project |

---

## Table of Contents

1. [Executive Summary](#executive-summary)
2. [Features by Experience & User](#features-by-experience--user)
   - [1. County, State, COG & Regional Hosting Operators](#1-county-state-cog--regional-hosting-operators)
   - [2. Residents & Community Members (Per-Town Portal)](#2-residents--community-members-per-town-portal)
   - [3. Town Staff, Dispatchers & Field Crews](#3-town-staff-dispatchers--field-crews)
   - [4. Department Heads & Municipal Administrators](#4-department-heads--municipal-administrators)
   - [5. Municipal Clerks, Legal & Records Officers](#5-municipal-clerks-legal--records-officers)
   - [6. Town IT, Security & Operations Teams](#6-town-it-security--operations-teams)
   - [7. Researchers, Urban Planners & Policy Analysts](#7-researchers-urban-planners--policy-analysts)
   - [8. Developers & Civic-Tech Integrators](#8-developers--civic-tech-integrators)
3. [Master List of All Features](#master-list-of-all-features)
4. [How Regional Multi-Town Architecture Works](#how-regional-multi-town-architecture-works)
5. [Quick Start: Launching a Regional Hub](#quick-start)
6. [Security, Isolation & Compliance Model](#security-isolation--compliance-model)
7. [Day-2 Operations: Fleet Backups, Updates & Monitoring](#day-2-operations-fleet-backups-updates--monitoring)
8. [Documentation Index](#documentation-index)
9. [Sustainability, Nonprofit Status & License](#sustainability-nonprofit-status--license)

---

## Features by Experience & User

Pinpoint 311 Regional Hosting serves **eight distinct user experiences**: the regional operator managing the multi-town fleet, plus the seven municipal user roles inside each provisioned town instance.

---

### 1. County, State, COG & Regional Hosting Operators

*Provision new municipalities in under two minutes, monitor fleet-wide container health and disk usage, manage shared or per-town API integrations, and run isolated backups from a single control plane.*

| Live Fleet Health & Resource Telemetry | Version Control & Safe Upgrade Advisory | Fleet Backups & Disaster Recovery |
| :---: | :---: | :---: |
| <img src="https://www.pinpoint311.org/product/it-health.webp" alt="Regional Fleet Health and Telemetry" width="320"> | <img src="https://www.pinpoint311.org/product/it-version.webp" alt="Fleet Version Control and Upgrade Advisory" width="320"> | <img src="https://www.pinpoint311.org/product/it-backups.webp" alt="Encrypted Per-Town Backups and Restore" width="320"> |

#### Key Capabilities for Regional Operators
- **5-Step Guided Town Provisioning Wizard**:
  1. **Town Identity & Subdomain**: Set the municipality display name, URL slug (`<slug>.yourregion.gov` or custom domain), county/state, and timezone.
  2. **Official Boundary Lookup**: Fetch the official municipal polygon directly from the **US Census TIGERweb API** by state and town name (or upload custom GeoJSON) with live map preview.
  3. **Initial Town Administrator Account**: Create or auto-generate the town's initial administrator credentials with forced first-login password rotation or OIDC SSO binding.
  4. **Shared or Custom Integrations**: Inherit regional defaults for SMTP email, Twilio SMS, Google Maps, and Vertex AI—or supply town-specific credentials encrypted at rest.
  5. **Automated Stack Launch**: Streams live SSE progress as the control plane generates fresh cryptographic secrets, writes an isolated `.env` and Docker Compose stack, runs Alembic migrations, seeds municipal categories, and registers the live Traefik TLS route.
- **Fleet Overview & Host Telemetry Dashboard**:
  - Real-time CPU, RAM, swap, and disk capacity gauges for the regional host server.
  - Per-town status cards displaying container health (`healthy`, `degraded`, `stopped`), active request counts, database size, media volume usage, and direct one-click launch links.
- **Per-Town Lifecycle & Day-2 Operations**:
  - **Start / Stop / Restart** individual town stacks without affecting neighboring municipalities.
  - **Live Container Log Streaming**: Inspect `backend`, `frontend`, `worker`, `db`, or `redis` logs for any town directly in the browser.
  - **Per-Town Encrypted Backups & Offboarding Export**: Trigger full PostgreSQL + media snapshots for any town—allowing a municipality to graduate to its own self-hosted server at any time with zero lock-in.
  - **Scoped Operator Audit Trail**: Every provisioning action, stack restart, backup, and configuration update is logged with operator identity and timestamp.

---

### 2. Residents & Community Members (Per-Town Portal)

*Each provisioned municipality receives its own branded resident portal (`https://<town>.yourregion.gov`) where residents report issues in under 60 seconds with no login required.*

| Resident Portal Home | 4-Step Guided Report Intake | Public Request Tracker & Map |
| :---: | :---: | :---: |
| <img src="https://www.pinpoint311.org/product/resident-home.webp" alt="Resident Portal Home" width="320"> | <img src="https://www.pinpoint311.org/product/report-form.webp" alt="4-Step Guided Report Form" width="320"> | <img src="https://www.pinpoint311.org/product/res-track.webp" alt="Resident Request Tracker" width="320"> |

#### Key Capabilities for Residents
- **No Account Required**: Submit anonymously or provide an optional email/phone for automatic status updates.
- **4-Step Guided Intake**: Category selection with safety disclosures → GPS/address pin drop or selectable infrastructure asset pin → up to 3 photos (client-side EXIF stripped + server-side face/license-plate blurred) → instant tracking ID (`REQ-YYYYMMDD-XXXX`).
- **Automatic Boundary & Road Jurisdiction Guidance**: Detects whether a pin falls inside the town's TIGERweb polygon and identifies whether the road is maintained by the town, the county, or the state DOT.
- **Nearby Duplicate Prevention & "+1 Me Too" Upvoting**: Shows active nearby tickets on the map during intake so residents can upvote and subscribe to existing reports.
- **106 Languages & WCAG 2.1 AA Accessibility**: Full UI and dynamic translation across 106 languages (including RTL support), high-contrast mode, keyboard navigation, and installable mobile PWA support.

---

### 3. Town Staff, Dispatchers & Field Crews

*Each town's staff log into their own isolated workspace to triage reports, inspect GIS context, dispatch multi-stop work orders, and resolve issues from the office or field.*

| Automatic Road & Jurisdiction Detection | Spatial Asset & Infrastructure Context |
| :---: | :---: |
| <img src="https://www.pinpoint311.org/product/staff-route.webp" alt="Automatic Road and Jurisdiction Detection" width="460"> | <img src="https://www.pinpoint311.org/product/staff-asset.webp" alt="Spatial Asset and Infrastructure Context" width="460"> |

| AI Vision & Priority Triage | Work Orders & Multi-Stop Route Optimization |
| :---: | :---: |
| <img src="https://www.pinpoint311.org/product/staff-ai.webp" alt="AI Vision and Priority Triage" width="460"> | <img src="https://www.pinpoint311.org/product/staff-workorder.webp" alt="Work Orders and Route Optimization" width="460"> |

| SLA Countdown & Breach Monitoring | Operational Performance & Department Metrics |
| :---: | :---: |
| <img src="https://www.pinpoint311.org/product/staff-sla.webp" alt="SLA Countdown and Breach Monitoring" width="460"> | <img src="https://www.pinpoint311.org/product/staff-stats.webp" alt="Operational Performance and Department Metrics" width="460"> |

#### Key Capabilities for Staff & Field Crews
- **Unified Triage Queue (Table, Split-Map & KanBan Views)** with multi-dimensional filtering, batch actions, and duplicate merging.
- **Spatial & Infrastructure Context**: Automatic road ownership classification (local vs. county vs. state route), parcel block/lot lookup, linked municipal asset IDs, and nearby historical request overlays.
- **Human-in-the-Loop AI Triage**: Optional Gemini 2.5 photo and text analysis recommends a `1–10` priority score, severity classification, and engineering summary—always requiring staff confirmation.
- **Work Orders & Multi-Stop OSRM Routing**: Bundle multiple tickets into a crew work order with optimized turn-by-turn driving directions, labor/material cost logging, and mobile completion photo capture.
- **SLA Timers & Two-Way Multilingual Replies**: Real-time SLA countdown badges and automatic translation of staff updates into the resident's chosen language.

---

### 4. Department Heads & Municipal Administrators

*Each town's administrators independently configure their own categories, custom intake forms, routing rules, GIS layers, branding, and staff permissions.*

| Service Categories & Custom Intake Builder | Visual Routing Rules & SLA Engine | Guided Town Setup & GIS Configuration |
| :---: | :---: | :---: |
| <img src="https://www.pinpoint311.org/product/admin-categories.webp" alt="Service Categories and Intake Builder" width="320"> | <img src="https://www.pinpoint311.org/product/admin-routing.webp" alt="Visual Routing Rules and SLA Engine" width="320"> | <img src="https://www.pinpoint311.org/product/admin-setup.webp" alt="Guided Town Setup and GIS Configuration" width="320"> |

#### Key Capabilities for Town Administrators
- **Service Category & Dynamic Intake Form Builder**: Custom icons, colors, SLA targets, disclosures, and category-specific intake questions.
- **Automated Routing Rules Engine**: Route tickets by category, geographic zone/ward polygon, road ownership, asset layer, or priority threshold.
- **GIS & Infrastructure Layer Manager**: Upload custom GeoJSON asset layers (streetlights, hydrants, storm drains, snow routes, wards) and edit municipal boundaries.
- **White-Label Branding & RBAC**: Configure town seal, color palette, welcome copy, departments, and staff roles (`Admin`, `Staff`, `Researcher`).

---

### 5. Municipal Clerks, Legal & Records Officers

*Each town retains complete legal custody of its records with a dedicated FOIA/OPRA redaction studio, legal holds, and a cryptographic audit chain.*

| Public Records, Redaction Studio & Retention Holds | Cryptographic Hash-Chained Audit Timeline |
| :---: | :---: |
| <img src="https://www.pinpoint311.org/product/admin-compliance.webp" alt="Public Records Redaction Studio and Compliance" width="460"> | <img src="https://www.pinpoint311.org/product/staff-timeline.webp" alt="Tamper-Evident Audit Timeline" width="460"> |

#### Key Capabilities for Clerks & Records Officers
- **Tamper-Evident SHA-256 Hash-Chained Audit Ledger** with one-click mathematical chain integrity verification.
- **Interactive FOIA / OPRA Redaction Studio** for redacting text PII and drawing permanent redaction boxes on photos before exporting certified PDF/ZIP disclosure packages.
- **Litigation / Legal Holds & Retention Schedules** to lock records during active legal or public-records proceedings.

---

### 6. Town IT, Security & Operations Teams

*Town IT directors can monitor their instance health, configure municipal SSO/MFA, manage API keys, and download portable backups at any time.*

- **Enterprise OIDC / Auth0 SSO & TOTP MFA** per municipality.
- **In-App Health, Version Advisory & Encrypted Backups** with zero vendor lock-in: any regionally hosted town can export its database + media archive and run standalone on its own hardware whenever desired.

---

### 7. Researchers, Urban Planners & Policy Analysts

*Analyze longitudinal civic trends, spatial heatmaps, and anonymized open datasets without exposing resident PII.*

| Longitudinal Trends, Heatmaps & Equity Analytics | Natural-Language AI Research Assistant |
| :---: | :---: |
| <img src="https://www.pinpoint311.org/product/research.webp" alt="Research Portal Heatmaps and Longitudinal Analytics" width="460"> | <img src="https://www.pinpoint311.org/product/research-ai.webp" alt="AI Research Assistant and Spatial Pattern Discovery" width="460"> |

- **Zero-PII `Researcher` Role** with server-side redaction of all personal contact data and internal staff notes.
- **Choropleth, Hexbin & Kernel Heatmaps**, time-series decomposition, natural-language AI research queries, and one-click `CSV` / `GeoJSON` exports.

---

### 8. Developers & Civic-Tech Integrators

*Every provisioned town exposes standard Open311 GeoReport v2 and REST APIs under its own subdomain.*

- **Open311 GeoReport v2 (`JSON` & `XML`)** at `https://<town>.yourregion.gov/open311/v2/...`
- **REST API with OpenAPI 3.1 / Swagger UI**, scoped API keys, HMAC-SHA256 signed outbound webhooks, embeddable `<script>` report widget, and Model Context Protocol (MCP) server.

---

## Master List of All Features

Below is the complete master inventory of features across both the **Regional Multi-Town Control Plane** and each **Provisioned Municipal Instance**.

### A. Regional Multi-Town Control Plane (`centralizedhosting` Exclusive)
- [x] **Multi-Town Regional Operations Console** (`console.yourregion.gov`)
- [x] **5-Step Guided Town Provisioning Wizard** with live Server-Sent Events (SSE) deployment streaming
- [x] **Automated US Census TIGERweb Municipal Boundary Discovery & Preview** during town onboarding
- [x] **Hard Per-Town Infrastructure Isolation** (separate Docker Compose project, PostgreSQL + PostGIS database, Redis broker, media volume, and `SECRET_KEY` per town)
- [x] **Dynamic Zero-Downtime Traefik v3 Edge Routing** (file-provider hot-reload for `<slug>.yourregion.gov` and custom municipal domains)
- [x] **Automated Let's Encrypt ACME TLS Certificate Provisioning & Renewal**
- [x] **Host-Level CPU, RAM, Disk & Swap Telemetry Dashboard**
- [x] **Per-Town Container Health, Request Volume & Storage Footprint Cards**
- [x] **One-Click Per-Town Lifecycle Controls** (`Start`, `Stop`, `Restart`, `Inspect Logs`, `Run Migrations`)
- [x] **Regional Shared Integration Defaults** (optional shared SMTP, Twilio, Maps, or Vertex AI credentials with per-town override support)
- [x] **Per-Town Encrypted Backup & Zero-Lock-In Offboarding Export** (graduate any town to standalone self-hosting in minutes)
- [x] **Regional Operator Authentication, Brute-Force Lockout & Audit Trail**

### B. Resident Reporting & Public Portal (Included in Every Town Instance)
- [x] **Zero-Account Anonymous & Contact-Optional Submission**
- [x] **4-Step Guided Intake Wizard** (Category → Map/Asset Location → Photo & Custom Questions → Review)
- [x] **Interactive Pin Drop & Address Autocomplete** (Google Maps Vector/Satellite or free OpenStreetMap/Nominatim fallback)
- [x] **Selectable Municipal Infrastructure Assets on Map** (tap a streetlight, hydrant, storm drain, or park asset)
- [x] **Real-Time Municipal Boundary Verification** (PostGIS `ST_Contains` check against the town's polygon)
- [x] **Out-of-Bounds & Road Jurisdiction Diversion** (automatically detects county/state DOT roads and displays referral contacts)
- [x] **Real-Time Nearby Duplicate Detection & "+1 Me Too" Upvoting**
- [x] **Client-Side Image Compression & EXIF GPS Stripping**
- [x] **Multi-Photo Upload (Up to 3 Photos)** with automatic local YOLOv8 face and license-plate blurring
- [x] **Human-Readable Tracking IDs (`REQ-YYYYMMDD-XXXX`)** and magic tracking links
- [x] **Public Community Map & Request Directory** with before/after resolution photo comparisons
- [x] **Automated Multi-Channel Resident Notifications** via Email (SMTP/SendGrid), SMS (Twilio), and Web Push (VAPID)
- [x] **106-Language Interface & Dynamic Content Translation** with full RTL support (`ar`, `he`, `fa`, `ur`)
- [x] **WCAG 2.1 AA Accessibility Suite** & **Installable Mobile PWA**

### C. Staff Triage, Dispatch & Field Operations
- [x] **Unified Staff Console** with Table View, Split-Screen Map View, and Drag-and-Drop **KanBan Board**
- [x] **Multi-Dimensional Filtering & Saved Views** (status, priority `1–10`, department, category, zone, SLA state, assignee, date range)
- [x] **Automatic Road & Route Ownership Detection** (municipal vs. county vs. state DOT centerlines + OpenStreetMap)
- [x] **Parcel, Block/Lot, Zoning & Nearby Historical Request Context Panels**
- [x] **Internal Staff Notes vs. Public Resident Updates** with Canned Response templates
- [x] **Multilingual Two-Way Staff/Resident Translation**
- [x] **Batch Operations Toolbar** & **Duplicate Ticket Merge Workflow**
- [x] **Work Order Management System** with **OSRM Multi-Stop Turn-by-Turn Route Optimization**
- [x] **Labor, Material & Cost Tracking** per request and work order
- [x] **Mobile Field View** for on-site photo capture and ticket sign-off
- [x] **SLA Countdown Badges & Automated Escalation Digests**

### D. AI & Spatial Intelligence (Optional / Human-in-the-Loop)
- [x] **Multimodal Photo & Text Triage (Gemini 2.5 via Vertex AI)** with `1–10` priority recommendation and reasoning
- [x] **Semantic Vector Embeddings (`pgvector`)** for meaning-based search and duplicate clustering
- [x] **AI Executive Briefing & Morning Operations Summary**
- [x] **AI Research Assistant** for natural-language queries over anonymized civic datasets
- [x] **AI PII Redaction Suggestion** for public-records requests
- [x] **Strict Core-Mode Fallback** (100% functional without any AI keys configured)

### E. Municipal Administration, Legal Compliance & Integrations
- [x] **Interactive Town Onboarding Wizard**, **Category & Custom Form Builder**, and **Automated Routing Rules Engine**
- [x] **Custom GIS GeoJSON Map Layer Manager** & **White-Label Branding Studio**
- [x] **Role-Based Access Control (RBAC)** (`Admin`, `Staff`, `Researcher`) with per-department scoping
- [x] **Tamper-Evident SHA-256 Hash-Chained Audit Log** with one-click integrity verification
- [x] **Interactive FOIA / OPRA Redaction Studio** (text + photo canvas redaction → certified PDF/ZIP package)
- [x] **Litigation / Legal Hold Lock** & **Automated Retention Policies**
- [x] **Zero-PII Research Portal** with heatmaps, longitudinal charts, and `CSV` / `GeoJSON` exports
- [x] **Enterprise OIDC / Auth0 SSO**, **TOTP MFA**, and **Fernet (`AES-128-CBC` + `HMAC-SHA256`) Secret Encryption at Rest**
- [x] **Open311 GeoReport v2 API (`JSON` & `XML`)**, **REST API (OpenAPI 3.1)**, **Signed Webhooks**, **Embeddable Widget**, and **MCP Server**

---

## How Regional Multi-Town Architecture Works

```mermaid
graph TB
    subgraph Edge["Shared Regional Edge (Traefik v3 · Automatic Let's Encrypt TLS)"]
        Traefik["Traefik Reverse Proxy\nDynamic File Provider + Docker Labels\n*.yourregion.gov · Custom Town Domains"]
    end

    subgraph ControlPlane["Regional Operations Control Plane (console.yourregion.gov)"]
        ConsoleUI["Regional Console UI\n5-Step Provisioning Wizard · Fleet Telemetry"]
        ConsoleAPI["Regional Provisioner & Fleet Manager\nTIGERweb Boundary Fetch · Stack Lifecycle · Backups"]
    end

    subgraph TownA["Town Instance A (Isolated Docker Project & Private Network)"]
        AppA["Frontend + FastAPI + Celery\n(Town A)"]
        DBA[("PostgreSQL 16 + PostGIS\n+ Redis + Media Volume\n(Town A Only)")]
        AppA --> DBA
    end

    subgraph TownB["Town Instance B (Isolated Docker Project & Private Network)"]
        AppB["Frontend + FastAPI + Celery\n(Town B)"]
        DBB[("PostgreSQL 16 + PostGIS\n+ Redis + Media Volume\n(Town B Only)")]
        AppB --> DBB
    end

    Traefik -->|"console.yourregion.gov"| ConsoleUI
    ConsoleUI --> ConsoleAPI
    ConsoleAPI -.->|"Provisions & Monitors"| TownA
    ConsoleAPI -.->|"Provisions & Monitors"| TownB
    Traefik -->|"town-a.yourregion.gov"| AppA
    Traefik -->|"town-b.yourregion.gov"| AppB
```

### Why Process & Database Isolation Beats Shared-Table Multi-Tenancy for Local Government

| Requirement | Shared-Database SaaS (`WHERE tenant_id = ?`) | Pinpoint 311 Regional Hosting (Per-Town Isolated Stack) |
| :--- | :--- | :--- |
| **FOIA / OPRA & Subpoena Scope** | Subpoenas or exports risk cross-tenant query bugs | Every town's database and media volume are physically separate |
| **Encryption & Signing Keys** | Single shared application key across all towns | Unique `SECRET_KEY`, database password, and Fernet key per town |
| **Maintenance & Restores** | Restoring one town's database requires table-level surgery | Restore or upgrade any single town without touching neighboring towns |
| **Municipal Sovereignty & Exit** | Proprietary schema; painful migration off the platform | 1-click `pg_dump` + media archive runs unmodified on any standalone Docker host |

---

## Quick Start

### 1. Launch the Regional Hosting Control Plane

**Prerequisites**: Linux host with Docker (`24.0+`) and Docker Compose (`v2.20+`), wildcard DNS (`*.yourregion.gov` and `console.yourregion.gov`) pointed at your server IP.

```bash
# 1. Clone the regional hosting repository
git clone https://github.com/Pinpoint-311/centralizedhosting.git
cd centralizedhosting

# 2. Configure the regional control plane environment
cp regional/.env.example regional/.env
# Edit regional/.env to set BASE_DOMAIN (e.g., yourregion.gov), ACME_EMAIL, and CONSOLE_ADMIN_PASSWORD

# 3. Start the Traefik edge router and Regional Operations Console
docker compose -f regional/docker-compose.regional.yml up -d
```

Open **`https://console.<your-base-domain>`** to log into the Regional Operations Console and launch your first municipality using the 5-Step Provisioning Wizard.

### 2. Or Launch a Single Standalone Town Stack Directly

Because `centralizedhosting` contains the full municipal stack at the repository root, you can also run a single standalone instance at any time:

```bash
./scripts/generate-secrets.sh
docker compose up -d
docker compose exec backend alembic upgrade head
```

---

## Security, Isolation & Compliance Model

1. **Zero Cross-Town Network or Database Access**: Each provisioned municipality runs inside its own dedicated Docker bridge network (`pinpoint_<slug>_net`). Only the frontend reverse-proxy container attaches to the shared `pinpoint_edge` Traefik network.
2. **Independent Cryptographic Secrets**: The provisioner generates a fresh 64-byte `SECRET_KEY`, database password, and Redis credential for every town. Third-party credentials in `system_settings` are encrypted at rest with **Fernet (`AES-128-CBC` + `HMAC-SHA256`)**.
3. **Automatic On-Upload PII Redaction**: Client-side EXIF GPS stripping plus local **YOLOv8 ONNX** face and license-plate blurring run inside each town's backend/worker before photos are persisted.
4. **Cryptographic SHA-256 Audit Ledger**: Each town maintains its own verifiable hash-chained audit trail (`audit_logs`) plus a separate regional operator audit log on the control plane.
5. **Enterprise Authentication**: Supports per-town **Auth0 / OIDC Single Sign-On** (Entra ID, Google Workspace, Okta), **TOTP Multi-Factor Authentication (MFA)**, and rate-limited regional operator authentication.

See [`SECURITY.md`](SECURITY.md) and [`docs/SECURITY_COMPLIANCE.md`](docs/SECURITY_COMPLIANCE.md) for full threat-modeling and compliance documentation.

---

## Day-2 Operations: Fleet Backups, Updates & Monitoring

### Safely Updating Town Instances & the Control Plane

Pinpoint 311 **never auto-updates itself in place**. Regional operators and municipal IT directors control maintenance windows explicitly.

**Take a backup first**, then pull the latest verified container images and apply migrations:

```bash
# 1. Take a backup first (database + uploaded media + configuration)
./scripts/backup.sh

# 2. Pull the latest release images and restart containers
docker compose pull
docker compose up -d

# 3. Apply any new database schema migrations
docker compose exec backend alembic upgrade head
```

### Automated Backups & Municipal Offboarding

Every town instance can be backed up on demand from the **Regional Operations Console**, from the town's own **Admin → IT & Backups** tab, or via `./scripts/backup.sh` / `./scripts/restore.sh`, with optional automated replication to S3-compatible object storage.

---

## Documentation Index

| Guide | Description |
| :--- | :--- |
| **[Regional Hosting Guide](regional/README.md)** | Deep dive into the Regional Operations Console, Traefik wildcard TLS routing, provisioning internals, and multi-town sizing |
| **[Admin & Staff User Guide](docs/ADMIN_GUIDE.md)** | Complete walkthrough of daily triage, routing rules, categories, GIS layers, work orders, and FOIA/OPRA redaction |
| **[Self-Hosting & Production Deployment](docs/SELF_HOSTING.md)** | Step-by-step Linux server setup, TLS certificates, DNS, environment variables, and reverse-proxy configuration |
| **[System Architecture](docs/ARCHITECTURE.md)** | Database schema, PostGIS spatial queries, Celery pipelines, and security boundaries |
| **[REST & Open311 API Reference](docs/API.md)** | Endpoints, authentication, Open311 GeoReport v2 XML/JSON examples, and webhook payload signatures |
| **[Operations & Runbook](docs/OPERATIONS.md)** | Monitoring, backup/restore procedures, log rotation, scaling workers, and upgrade checklists |
| **[Security & Compliance Whitepaper](docs/SECURITY_COMPLIANCE.md)** | Threat model, cryptographic audit chain design, per-town isolation, and PII handling |
| **[Accessibility Conformance (WCAG 2.1 AA)](docs/ACCESSIBILITY.md)** | Screen-reader testing, keyboard navigation map, contrast ratios, and multilingual RTL support |
| **[Disaster Recovery Plan](docs/DISASTER_RECOVERY.md)** | RPO/RTO targets, bare-metal restoration steps, and failover verification |
| **[Troubleshooting Guide](docs/TROUBLESHOOTING.md)** | Solutions for common Docker, PostGIS, Traefik, map tile, and SMTP issues |

---

## Sustainability, Nonprofit Status & License

- **501(c)(3) Nonprofit Project**: Pinpoint 311 is fiscally sponsored by **The Hack Foundation (d.b.a. Hack Club)**, a registered 501(c)(3) public charity (**EIN `81-2908499`**). All financial transactions are publicly transparent on [Hack Club Bank (HCB)](https://hcb.hackclub.com/pinpoint-311).
- **Zero Lock-In Guarantee**: Every regionally hosted town owns 100% of its isolated PostgreSQL database and media volume and can export or transition to standalone self-hosting at any time.
- **License**: Released under the **[MIT License](LICENSE)** — free for municipal, county, state, academic, commercial, and private use forever.
