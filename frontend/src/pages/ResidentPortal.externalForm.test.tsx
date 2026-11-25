// @vitest-environment jsdom
import type React from 'react';
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render as rtlRender, screen, cleanup, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

/**
 * Location-first mode with a town that takes reports on another system
 * (SeeClickFix): the front door sends its categories as routing_mode
 * "external_form", and the last step is that town's own form, embedded.
 * Fictional places throughout.
 */

const PORTAL = 'https://seeclickfix.com/web_portal/Fict10nal';

const { state, api } = vi.hoisted(() => {
    const BIRCH = { id: 'birchfield', name: 'Birchfield Borough', color: '#38bdf8', seal_url: null };
    const ALDER = { id: 'alder', name: 'Alder Township', color: '#22c55e', seal_url: null };
    const form = (id: number) => ({
        url_template: `https://seeclickfix.com/web_portal/Fict10nal/report/category/${id}/location/{lat},{lng}?embed=true`,
        open_url_template: `https://seeclickfix.com/web_portal/Fict10nal/report/category/${id}/location/{lat},{lng}`,
        provider_name: 'SeeClickFix',
    });
    const svc = (id: number, code: string, name: string, extra: object = {}) => ({
        id, service_code: code, service_name: name, description: null, icon: 'Construction',
        is_active: true, display_order: id, departments: [], location_mode: 'required',
        routing_mode: 'road_based', routing_config: {}, ...extra,
    });
    const lists: Record<string, any[]> = {
        birchfield: [
            svc(1, 'scf-7032', 'Pothole', { handled_by: BIRCH, routing_mode: 'external_form',
                routing_config: { external_form: form(7032) } }),
            svc(2, 'scf-7049', 'Traffic Light Problem', { handled_by: BIRCH, routing_mode: 'third_party',
                routing_config: { message: 'Call Birchfield Borough.', third_party_name: 'Birchfield Borough',
                    contacts: [{ name: 'Birchfield Borough', phone: '555-0102', url: null, email: null }] } }),
        ],
        alder: [svc(1, 'POTHOLE', 'Pothole', { handled_by: ALDER })],
    };
    const resolutions: Record<string, any> = {
        birchfield: { status: 'member', key: 'member:Birchfield Borough', notice: null, place: BIRCH },
        alder: { status: 'member', key: 'member:Alder Township', notice: null, place: ALDER },
    };
    const which = (lat: number) => (lat > 40.15 && lat < 40.2 ? 'birchfield' : 'alder');
    const state = { settings: { township_name: 'Lakemoor County', location_first: true } as any, townList: [] as any[] };
    const api = {
        getServices: vi.fn(async (near?: { lat: number; lng: number }) => (near ? lists[which(near.lat)] : state.townList)),
        resolveLocation: vi.fn(async (lat: number) => resolutions[which(lat)]),
        getMapsConfig: vi.fn(async () => ({
            map_provider: 'google', map_credentials: { apiKey: 'k' }, map_provider_missing: [],
            township_boundary: null, region_outlines: [],
        })),
        getMapLayers: vi.fn(async () => []),
        getPublicRequests: vi.fn(async () => []),
        roadCheck: vi.fn(async (_code: string, _lat?: number, _lng?: number): Promise<any> =>
            ({ blocked: false, detected_road: null })),
        createRequest: vi.fn(async () => ({ service_request_id: 'REQ-1' })),
        reportRedirectVisitEnd: vi.fn(),
    };
    return { state, api, lists, form };
});

vi.mock('../services/api', () => ({ api, default: api }));
vi.mock('../components/StaffDashboardMap', () => ({ default: () => null }));
vi.mock('../components/TrackRequests', () => ({ default: () => <div data-testid="tracker">tracker</div> }));
vi.mock('../components/LocationPicker', () => ({
    default: (props: any) => (
        <div data-testid={props.outlineCategory ? 'form-picker' : 'home-picker'}>
            <button type="button" onClick={() => props.onChange({ address: '12 Elm Street', lat: 40.1812, lng: -74.8213 })}>
                pin birchfield
            </button>
            <button type="button" onClick={() => props.onChange({ address: '1 Main St', lat: 40.12, lng: -74.95 })}>
                pin alder
            </button>
        </div>
    ),
}));
vi.mock('../context/SettingsContext', () => ({
    useSettings: () => ({ settings: state.settings, isLoading: false, refreshSettings: () => { } }),
}));
vi.mock('../context/TranslationContext', () => ({
    useTranslation: () => ({ language: 'en', setLanguage: () => { } }),
}));

import { MemoryRouter } from 'react-router-dom';
import { AccessibilityProvider } from '../context/AccessibilityContext';
import ResidentPortal from './ResidentPortal';
import { fillFormUrl } from '../components/ExternalFormStep';

const render = (ui: React.ReactElement) =>
    rtlRender(ui, {
        wrapper: ({ children }) => (
            <MemoryRouter>
                <AccessibilityProvider>{children}</AccessibilityProvider>
            </MemoryRouter>
        ),
    });

beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    localStorage.setItem('disclaimer_acknowledged_v1', 'true');
    window.history.replaceState(null, '', '/');
    window.scrollTo = vi.fn();
    Element.prototype.scrollIntoView = vi.fn();
    if (!window.matchMedia) {
        (window as any).matchMedia = () => ({ matches: false, addEventListener: () => { }, removeEventListener: () => { } });
    }
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => { cb(0); return 0; });
    vi.stubGlobal('cancelAnimationFrame', () => { });
    globalThis.fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) }) as any;
    state.settings = { township_name: 'Lakemoor County', location_first: true };
    state.townList = [];
    Object.values(api).forEach((fn) => (fn as any).mockClear?.());
    api.roadCheck.mockImplementation(async () => ({ blocked: false, detected_road: null }));
});

afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
});

type User = ReturnType<typeof userEvent.setup>;

async function pickPothole(user: User, where: 'birchfield' | 'alder' = 'birchfield') {
    render(<ResidentPortal />);
    await user.click(await screen.findByRole('button', { name: `pin ${where}` }));
    await user.click(await screen.findByRole('button', { name: /^Pothole/ }));
    await screen.findByRole('heading', { level: 1, name: 'Pothole' });
}

describe('a category on the town\'s own form', () => {
    it('embeds the town\'s form at the pin, with a link out and no form of ours', async () => {
        api.roadCheck.mockImplementation(async () => ({
            blocked: false, detected_road: null,
            external_form: {
                url_template: `${PORTAL}/report/category/7032/location/{lat},{lng}?embed=true`,
                open_url_template: `${PORTAL}/report/category/7032/location/{lat},{lng}`,
                provider_name: 'SeeClickFix',
            },
        }));
        const user = userEvent.setup();
        await pickPothole(user);
        const step = await screen.findByTestId('external-form-step');
        expect(within(step).getByRole('heading', { name: "Finish on Birchfield Borough's form" })).toBeTruthy();
        const frame = step.querySelector('iframe')!;
        expect(frame.getAttribute('src')).toBe(`${PORTAL}/report/category/7032/location/40.181200,-74.821300?embed=true`);
        expect(frame.getAttribute('title')).toBe('Birchfield Borough report form');
        expect(frame.getAttribute('sandbox')).toBe('allow-scripts allow-forms allow-same-origin allow-popups');
        const link = within(step).getByRole('link', { name: /Open in new tab/ });
        expect(link.getAttribute('href')).toBe(`${PORTAL}/report/category/7032/location/40.181200,-74.821300`);
        expect(link.getAttribute('target')).toBe('_blank');
        expect(link.getAttribute('rel')).toContain('noopener');
        // The spot is still checked (state and county roads), and nothing is filed here.
        await waitFor(() => expect(api.roadCheck).toHaveBeenCalledWith('scf-7032', 40.1812, -74.8213));
        expect(screen.queryByLabelText(/Description/)).toBeNull();
        expect(screen.queryByRole('button', { name: /Submit Request/ })).toBeNull();
        expect(api.createRequest).not.toHaveBeenCalled();
    });

    it('uses the category\'s own form while the check has not answered', async () => {
        api.roadCheck.mockImplementation(() => new Promise(() => { }));
        const user = userEvent.setup();
        await pickPothole(user);
        const frame = (await screen.findByTestId('external-form-step')).querySelector('iframe')!;
        expect(frame.getAttribute('src')).toContain('/report/category/7032/location/40.181200,-74.821300?embed=true');
    });

    it('a county road sends it to our own form instead', async () => {
        api.roadCheck.mockImplementation(async () => ({ blocked: false, detected_road: null, external_form: null }));
        const user = userEvent.setup();
        await pickPothole(user);
        expect(await screen.findByLabelText(/Description/)).toBeTruthy();
        expect(screen.queryByTestId('external-form-step')).toBeNull();
        expect(screen.getByRole('button', { name: /Submit Request/ })).toBeTruthy();
    });

    it('a state highway shows who handles it instead of any form', async () => {
        api.roadCheck.mockImplementation(async () => ({
            blocked: true, block_type: 'road_based', jurisdiction: 'State Department of Transportation',
            message: 'State highways are maintained by the state.', message_is_default: false,
            contacts: [{ name: 'State Department of Transportation', phone: '555-0199' }],
            road: 'State Highway 29', detected_road: { name: 'State Highway 29', distance_m: 8 },
            external_form: null,
        }));
        const user = userEvent.setup();
        await pickPothole(user);
        expect((await screen.findAllByText(/State Department of Transportation/)).length).toBeGreaterThan(0);
        expect(screen.queryByTestId('external-form-step')).toBeNull();
        expect(screen.queryByLabelText(/Description/)).toBeNull();
    });

    it('a type the town does not take online shows its phone', async () => {
        const user = userEvent.setup();
        render(<ResidentPortal />);
        await user.click(await screen.findByRole('button', { name: 'pin birchfield' }));
        await user.click(await screen.findByRole('button', { name: /^Traffic Light Problem/ }));
        expect(await screen.findByText(/555-0102/)).toBeTruthy();
        expect(screen.queryByTestId('external-form-step')).toBeNull();
    });

    it('a Pinpoint town is unchanged: our form, no frame', async () => {
        const user = userEvent.setup();
        await pickPothole(user, 'alder');
        expect(await screen.findByLabelText(/Description/)).toBeTruthy();
        expect(screen.queryByTestId('external-form-step')).toBeNull();
        expect(document.querySelector('iframe')).toBeNull();
    });
});

describe('a town portal (mode off)', () => {
    it('never embeds a form, whatever a category carries', async () => {
        state.settings = { township_name: 'Testville' };
        state.townList = [{
            id: 1, service_code: 'X', service_name: 'Pothole', description: null, icon: 'Construction',
            is_active: true, display_order: 1, departments: [], location_mode: 'optional',
            routing_mode: 'road_based',
            routing_config: { external_form: { url_template: `${PORTAL}/report/category/1/location/{lat},{lng}` } },
        }];
        const user = userEvent.setup();
        render(<ResidentPortal />);
        await user.click(await screen.findByRole('button', { name: /^Pothole/ }));
        expect(await screen.findByLabelText(/Description/)).toBeTruthy();
        expect(screen.queryByTestId('external-form-step')).toBeNull();
    });
});

describe('fillFormUrl', () => {
    it('fills the pin and refuses anything but https', () => {
        expect(fillFormUrl('https://a.example/{lat},{lng}', 1.5, -2)).toBe('https://a.example/1.500000,-2.000000');
        expect(fillFormUrl('javascript:alert({lat})', 1, 2)).toBeNull();
        expect(fillFormUrl('http://a.example/{lat}', 1, 2)).toBeNull();
        expect(fillFormUrl(undefined, 1, 2)).toBeNull();
        expect(fillFormUrl('https://a.example/{lat}', NaN, 2)).toBeNull();
    });
});
