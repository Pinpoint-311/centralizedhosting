// @vitest-environment jsdom
import type React from 'react';
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render as rtlRender, screen, cleanup, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

/**
 * Location-first mode: the portal a regional front door (hub/) serves, where
 * the resident picks the spot before the problem. Off everywhere else -- the
 * last block checks a town's portal does none of this.
 */

const SPOTS = {
    hamilton: { address: '1 Main St, Hamilton', lat: 40.21, lng: -74.68 },
    ewing: { address: '2 Elm St, Ewing', lat: 40.27, lng: -74.8 },
    pennington: { address: '3 Oak St, Pennington', lat: 40.33, lng: -74.79 },
    outside: { address: 'Far away', lat: 39.0, lng: -75.5 },
} as const;

const { state, api } = vi.hoisted(() => {
    const svc = (id: number, code: string, name: string, extra: object = {}) => ({
        id, service_code: code, service_name: name, description: `${name} description`, icon: 'Circle',
        is_active: true, display_order: id, departments: [], location_mode: 'required',
        routing_mode: 'road_based', routing_config: {}, ...extra,
    });
    const HAM = { id: 'hamilton', name: 'Hamilton Township', color: '#1d4ed8', seal_url: null };
    const EWG = { id: 'ewing', name: 'Ewing Township', color: '#047857', seal_url: null };
    const CTY = { id: 'county', name: 'Mercer County', color: '#7c3aed', seal_url: null };
    const lists: Record<string, any[]> = {
        hamilton: [svc(1, 'POTHOLE', 'Pothole', { handled_by: HAM }), svc(2, 'STREETLIGHT', 'Streetlight out', { handled_by: HAM }),
            svc(3, 'PARK', 'County park', { handled_by: CTY })],
        ewing: [svc(1, 'TRASH', 'Missed trash', { handled_by: EWG }), svc(2, 'PARK', 'County park', { handled_by: CTY })],
        pennington: [svc(1, 'POTHOLE', 'Pothole on a county road', { handled_by: CTY }), svc(2, 'PARK', 'County park', { handled_by: CTY })],
        outside: [],
    };
    const resolutions: Record<string, any> = {
        hamilton: { status: 'member', key: 'member:Hamilton Township', notice: null,
            place: { id: 'hamilton', name: 'Hamilton Township', color: '#1d4ed8', seal_url: null } },
        ewing: { status: 'member', key: 'member:Ewing Township', notice: null,
            place: { id: 'ewing', name: 'Ewing Township', color: '#047857', seal_url: '/brand/seal/ewing',
                phone: '609-883-2900', url: 'https://ewing.example' } },
        pennington: { status: 'non_member', key: 'non_member:Pennington Borough',
            place: { id: null, name: 'Pennington Borough', color: null, seal_url: null },
            notice: { jurisdiction: 'Pennington Borough', message: 'Call borough hall for town services.',
                message_is_default: false,
                contacts: [{ name: 'Pennington Borough', phone: '609-737-0276', url: 'https://pennington.example', email: null }] } },
        outside: { status: 'outside', key: 'outside:', place: null, notice: null },
    };
    const which = (lat: number) =>
        lat === 40.21 ? 'hamilton' : lat === 40.27 ? 'ewing' : lat === 40.33 ? 'pennington' : 'outside';
    const state = {
        settings: { township_name: 'Mercer County', location_first: true } as any,
        pickerProps: [] as any[],
    };
    const api = {
        getServices: vi.fn(async (near?: { lat: number; lng: number }) => (near ? lists[which(near.lat)] : [])),
        resolveLocation: vi.fn(async (lat: number) => resolutions[which(lat)]),
        getMapsConfig: vi.fn(async () => ({
            map_provider: 'google', map_credentials: { apiKey: 'k' }, map_provider_missing: [],
            township_boundary: { type: 'Feature', properties: {}, geometry: { type: 'Polygon', coordinates: [] } },
            region_outlines: [{ id: 'hamilton', name: 'Hamilton Township', color: '#1d4ed8', geojson: {} },
                { id: 'ewing', name: 'Ewing Township', color: '#047857', geojson: {} }],
        })),
        getMapLayers: vi.fn(async () => []),
        getPublicRequests: vi.fn(async () => []),
        roadCheck: vi.fn(async () => ({ blocked: false, detected_road: null })),
        createRequest: vi.fn(async () => ({
            service_request_id: 'REQ-20261111-ABCD1234',
            handled_by: { id: 'county', name: 'Mercer County', track_url: 'https://county.example/#track/REQ-20261111-ABCD1234' },
        })),
        reportRedirectVisitEnd: vi.fn(),
    };
    return { state, api };
});

vi.mock('../services/api', () => ({ api, default: api }));
vi.mock('../components/StaffDashboardMap', () => ({ default: () => null }));
vi.mock('../components/TrackRequests', () => ({ default: () => <div data-testid="tracker">tracker</div> }));
/* The real picker needs a map SDK. This one records its props and offers one
 * button per known spot, standing in for a search result or a tap. The form's
 * picker is told apart by its outlineCategory. */
vi.mock('../components/LocationPicker', () => ({
    default: (props: any) => {
        state.pickerProps.push(props);
        const where = props.outlineCategory ? 'form' : 'home';
        return (
            <div data-testid={`${where}-picker`}>
                {(['hamilton', 'ewing', 'pennington', 'outside'] as const).map((k) => (
                    <button key={k} type="button" onClick={() => {
                        // The real picker re-checks the boundary when its value syncs,
                        // i.e. after onChange: report out-of-bounds in that order.
                        if (k === 'outside') setTimeout(() => props.onOutOfBounds?.(), 0);
                        props.onChange({
                        hamilton: { address: '1 Main St, Hamilton', lat: 40.21, lng: -74.68 },
                        ewing: { address: '2 Elm St, Ewing', lat: 40.27, lng: -74.8 },
                        pennington: { address: '3 Oak St, Pennington', lat: 40.33, lng: -74.79 },
                        outside: { address: 'Far away', lat: 39.0, lng: -75.5 },
                    }[k]);
                    }}>{`${where} pin ${k}`}</button>
                ))}
            </div>
        );
    },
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

const render = (ui: React.ReactElement) =>
    rtlRender(ui, {
        wrapper: ({ children }) => (
            <MemoryRouter>
                <AccessibilityProvider>{children}</AccessibilityProvider>
            </MemoryRouter>
        ),
    });

if (typeof window.PointerEvent === 'undefined') {
    (window as any).PointerEvent = class PointerEvent extends MouseEvent { };
}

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
    state.settings = { township_name: 'Mercer County', location_first: true };
    state.pickerProps = [];
    Object.values(api).forEach((fn) => (fn as any).mockClear?.());
});

afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
});

type User = ReturnType<typeof userEvent.setup>;

const pinAt = async (user: User, where: keyof typeof SPOTS, picker: 'home' | 'form' = 'home') => {
    await user.click(await screen.findByRole('button', { name: `${picker} pin ${where}` }));
};

describe('location-first home', () => {
    it('asks where first, in place of the category grid, with the county and town outlines', async () => {
        render(<ResidentPortal />);
        expect(await screen.findByRole('heading', { level: 1, name: 'How can we help?' })).toBeTruthy();
        expect(screen.getByRole('heading', { name: 'Choose a location' })).toBeTruthy();
        // Nothing to search until there is a spot.
        expect(screen.queryByLabelText('Search services...')).toBeNull();
        expect(screen.getByRole('button', { name: /Track Requests/ })).toBeTruthy();
        await screen.findByTestId('home-picker');
        // No problems before there is a spot, and no staff side.
        expect(screen.queryByRole('button', { name: /Pothole/ })).toBeNull();
        expect(screen.queryByRole('link', { name: 'Staff Login' })).toBeNull();
        const props = state.pickerProps.filter((p) => !p.outlineCategory).slice(-1)[0];
        expect(props.regionOutlines.map((r: any) => r.name)).toEqual(['Hamilton Township', 'Ewing Township']);
        expect(props.townshipBoundary).toMatchObject({ type: 'Feature' });
        // The spot-less list is never asked for.
        expect(api.getServices).not.toHaveBeenCalledWith();
    });

    it('a pin shows the town it falls within, then that spot\'s problems', async () => {
        const user = userEvent.setup();
        render(<ResidentPortal />);
        await pinAt(user, 'hamilton');
        const card = await screen.findByTestId('within-town-card');
        expect(within(card).getByText('This falls within')).toBeTruthy();
        expect(within(card).getByRole('heading', { name: 'Hamilton Township' })).toBeTruthy();
        expect(api.resolveLocation).toHaveBeenCalledWith(40.21, -74.68);
        expect(api.getServices).toHaveBeenCalledWith({ lat: 40.21, lng: -74.68 });
        expect(await screen.findByRole('button', { name: /Streetlight out/ })).toBeTruthy();
        expect(screen.getByRole('button', { name: /County park/ })).toBeTruthy();
        // The same search filters the spot's list.
        await user.type(screen.getByLabelText('Search services...'), 'street');
        expect(screen.queryByRole('button', { name: /^Pothole/ })).toBeNull();
        expect(screen.getByRole('button', { name: /Streetlight out/ })).toBeTruthy();
    });

    it('a seal is shown when the town has one', async () => {
        const user = userEvent.setup();
        const { container } = render(<ResidentPortal />);
        await pinAt(user, 'ewing');
        await screen.findByTestId('within-town-card');
        expect(container.querySelector('img[src="/brand/seal/ewing"]')).toBeTruthy();
    });

    it('a town outside the service shows its contacts and still offers the county\'s problems', async () => {
        const user = userEvent.setup();
        render(<ResidentPortal />);
        await pinAt(user, 'pennington');
        expect(await screen.findByText(/Pennington Borough handles this/)).toBeTruthy();
        expect(screen.getByText('Call borough hall for town services.')).toBeTruthy();
        expect(screen.getByRole('link', { name: /609-737-0276/ }).getAttribute('href')).toBe('tel:6097370276');
        expect(screen.queryByTestId('within-town-card')).toBeNull();
        expect(screen.getByRole('heading', { name: 'You can still report these here' })).toBeTruthy();
        expect(screen.getByRole('button', { name: /Pothole on a county road/ })).toBeTruthy();
    });

    it('outside the county says so and offers nothing', async () => {
        const user = userEvent.setup();
        render(<ResidentPortal />);
        await pinAt(user, 'outside');
        expect(await screen.findByText(/outside the service area/)).toBeTruthy();
        expect(api.getServices).not.toHaveBeenCalled();
        expect(screen.queryByRole('button', { name: /Pothole/ })).toBeNull();
    });
});

describe('location-first report', () => {
    it('the form starts at the spot, checks it, and files through the same call', async () => {
        const user = userEvent.setup();
        render(<ResidentPortal />);
        await pinAt(user, 'hamilton');
        await user.click(await screen.findByRole('button', { name: /^Pothole/ }));
        await screen.findByRole('heading', { level: 1, name: 'Pothole' });
        const formPicker = state.pickerProps.filter((p) => p.outlineCategory).slice(-1)[0];
        expect(formPicker.value).toEqual({ address: '1 Main St, Hamilton', lat: 40.21, lng: -74.68 });
        expect(formPicker.regionOutlines).toHaveLength(2);
        await waitFor(() => expect(api.roadCheck).toHaveBeenCalledWith('POTHOLE', 40.21, -74.68));

        await user.type(screen.getByLabelText(/Description/), 'Deep pothole by the school');
        await user.type(screen.getByLabelText(/^Email/), 'resident@example.com');
        await user.click(screen.getByRole('button', { name: /Submit Request/ }));
        await screen.findByRole('heading', { level: 1, name: 'Request submitted' });
        expect(api.createRequest).toHaveBeenCalledTimes(1);
        const sent = (api.createRequest.mock.calls[0] as any[])[0];
        expect(sent).toMatchObject({ service_code: 'POTHOLE', lat: 40.21, long: -74.68,
            address: '1 Main St, Hamilton', description: 'Deep pothole by the school' });
        // Who has it, for information.
        expect(screen.getByText(/Mercer County has your report/)).toBeTruthy();
        // And it can be followed on that town's own site too.
        const link = screen.getByTestId('town-track-link');
        expect(link.getAttribute('href')).toBe('https://county.example/#track/REQ-20261111-ABCD1234');
        expect(link.textContent).toContain("Also available on Mercer County's website");
    });

    it('moving the pin to a town without the category shows why on the form, with its categories and contacts', { timeout: 20000 }, async () => {
        const user = userEvent.setup();
        render(<ResidentPortal />);
        await pinAt(user, 'hamilton');
        await user.click(await screen.findByRole('button', { name: /^Pothole/ }));
        await screen.findByRole('heading', { level: 1, name: 'Pothole' });
        await user.type(screen.getByLabelText(/Description/), 'Something is broken here');

        await pinAt(user, 'ewing', 'form');
        const notice = await screen.findByTestId('spot-mismatch');
        expect(within(notice).getByRole('heading', { name: '"Pothole" is not included in Ewing Township\'s online reporting' })).toBeTruthy();
        expect(within(notice).getByRole('link', { name: /609-883-2900/ }).getAttribute('href')).toBe('tel:6098832900');
        // The form and its map stay; Submit waits.
        expect(screen.getByRole('heading', { level: 1, name: 'Pothole' })).toBeTruthy();
        expect(screen.getByTestId('form-picker')).toBeTruthy();
        expect((screen.getByRole('button', { name: /Submit Request/ }) as HTMLButtonElement).disabled).toBe(true);
        expect(screen.queryByRole('dialog')).toBeNull();

        await user.click(within(notice).getByRole('button', { name: /Missed trash/ }));
        await screen.findByRole('heading', { level: 1, name: 'Missed trash' });
        expect(screen.queryByTestId('spot-mismatch')).toBeNull();
        expect((screen.getByLabelText(/Description/) as HTMLTextAreaElement).value).toBe('Something is broken here');
        expect((screen.getByRole('button', { name: /Submit Request/ }) as HTMLButtonElement).disabled).toBe(false);
        const formPicker = state.pickerProps.filter((p) => p.outlineCategory).slice(-1)[0];
        expect(formPicker.value).toMatchObject({ lat: 40.27, lng: -74.8 });
    });

    it('moving the pin back clears the notice and the report is as it was', async () => {
        const user = userEvent.setup();
        render(<ResidentPortal />);
        await pinAt(user, 'hamilton');
        await user.click(await screen.findByRole('button', { name: /^Pothole/ }));
        await screen.findByRole('heading', { level: 1, name: 'Pothole' });
        await user.type(screen.getByLabelText(/Description/), 'Something is broken here');

        await pinAt(user, 'ewing', 'form');
        await screen.findByTestId('spot-mismatch');
        await pinAt(user, 'hamilton', 'form');
        await waitFor(() => expect(screen.queryByTestId('spot-mismatch')).toBeNull());
        expect(screen.getByRole('heading', { level: 1, name: 'Pothole' })).toBeTruthy();
        expect((screen.getByLabelText(/Description/) as HTMLTextAreaElement).value).toBe('Something is broken here');
        await waitFor(() => expect(within(screen.getByTestId('town-chip')).getByText('Hamilton Township')).toBeTruthy());
        expect((screen.getByRole('button', { name: /Submit Request/ }) as HTMLButtonElement).disabled).toBe(false);
    });

    it('moving the pin to a town outside the service names it and lists its contacts', async () => {
        const user = userEvent.setup();
        render(<ResidentPortal />);
        await pinAt(user, 'hamilton');
        await user.click(await screen.findByRole('button', { name: /^Streetlight/ }));
        await screen.findByRole('heading', { level: 1, name: 'Streetlight out' });
        await pinAt(user, 'pennington', 'form');
        const notice = await screen.findByTestId('spot-mismatch');
        expect(within(notice).getByRole('heading', { name: 'Pennington Borough does not participate in online reporting here' })).toBeTruthy();
        expect(within(notice).getByText('You can still reach them here')).toBeTruthy();
        expect(within(notice).getByRole('link', { name: /609-737-0276/ }).getAttribute('href')).toBe('tel:6097370276');
        // The county's categories there are one tap away.
        await user.click(within(notice).getByRole('button', { name: /Pothole on a county road/ }));
        await screen.findByRole('heading', { level: 1, name: 'Pothole on a county road' });
    });

    it('moving the pin within the same town keeps the form', async () => {
        const user = userEvent.setup();
        render(<ResidentPortal />);
        await pinAt(user, 'hamilton');
        await user.click(await screen.findByRole('button', { name: /^Pothole/ }));
        await screen.findByRole('heading', { level: 1, name: 'Pothole' });
        await pinAt(user, 'hamilton', 'form');
        await waitFor(() => expect(api.resolveLocation).toHaveBeenCalledTimes(2));
        expect(screen.getByRole('heading', { level: 1, name: 'Pothole' })).toBeTruthy();
        expect(screen.queryByTestId('spot-notice')).toBeNull();
        expect(within(screen.getByTestId('town-chip')).getByText('Hamilton Township')).toBeTruthy();
    });

    it('moving the pin into another town that offers the same category keeps the form as that town\'s', async () => {
        const user = userEvent.setup();
        render(<ResidentPortal />);
        await pinAt(user, 'hamilton');
        await user.click(await screen.findByRole('button', { name: /^County park/ }));
        await screen.findByRole('heading', { level: 1, name: 'County park' });
        await user.type(screen.getByLabelText(/Description/), 'Broken bench');

        await pinAt(user, 'ewing', 'form');
        await waitFor(() => expect(within(screen.getByTestId('town-chip')).getByText('Ewing Township')).toBeTruthy());
        expect(screen.getByRole('heading', { level: 1, name: 'County park' })).toBeTruthy();
        expect((screen.getByLabelText(/Description/) as HTMLTextAreaElement).value).toBe('Broken bench');
        expect(screen.queryByTestId('spot-notice')).toBeNull();
        await waitFor(() => expect(api.roadCheck).toHaveBeenLastCalledWith('PARK', 40.27, -74.8));

        await user.type(screen.getByLabelText(/^Email/), 'resident@example.com');
        await user.click(screen.getByRole('button', { name: /Submit Request/ }));
        await screen.findByRole('heading', { level: 1, name: 'Request submitted' });
        expect((api.createRequest.mock.calls[0] as any[])[0]).toMatchObject({ service_code: 'PARK', lat: 40.27, long: -74.8 });
    });

    it('moving the pin outside the county says so; moving it back leaves the form usable', async () => {
        const user = userEvent.setup();
        render(<ResidentPortal />);
        await pinAt(user, 'hamilton');
        await user.click(await screen.findByRole('button', { name: /^Pothole/ }));
        await screen.findByRole('heading', { level: 1, name: 'Pothole' });
        await pinAt(user, 'outside', 'form');
        const notice = await screen.findByTestId('spot-mismatch');
        expect(within(notice).getByRole('heading', { name: /^This location is outside / })).toBeTruthy();
        expect(within(notice).queryAllByRole('button')).toHaveLength(0);
        expect((screen.getByRole('button', { name: /Submit Request/ }) as HTMLButtonElement).disabled).toBe(true);

        await pinAt(user, 'hamilton', 'form');
        await waitFor(() => expect(screen.queryByTestId('spot-mismatch')).toBeNull());
        await waitFor(() => expect((screen.getByRole('button', { name: /Submit Request/ }) as HTMLButtonElement).disabled).toBe(false));
    });

    it('categories are grouped by who handles them, the town first', async () => {
        const user = userEvent.setup();
        render(<ResidentPortal />);
        await pinAt(user, 'hamilton');
        await screen.findByRole('button', { name: /^Pothole/ });
        const sections = screen.getAllByTestId('handler-section');
        expect(sections.map((x) => x.getAttribute('aria-label'))).toEqual(['Handled by Hamilton Township', 'Handled by Mercer County']);
        expect(within(sections[0]).getByRole('button', { name: /^Pothole/ })).toBeTruthy();
        expect(within(sections[1]).getByRole('button', { name: /^County park/ })).toBeTruthy();
    });

    it('a town outside the service shows the county\'s categories in one panel', async () => {
        const user = userEvent.setup();
        render(<ResidentPortal />);
        await pinAt(user, 'pennington');
        await screen.findByRole('button', { name: /Pothole on a county road/ });
        const sections = screen.getAllByTestId('handler-section');
        expect(sections).toHaveLength(1);
        expect(sections[0].getAttribute('aria-label')).toBe('Handled by Mercer County');
    });

    it('moving the home pin from one town to another just shows the new town', async () => {
        const user = userEvent.setup();
        render(<ResidentPortal />);
        await pinAt(user, 'hamilton');
        await screen.findByTestId('within-town-card');
        await pinAt(user, 'ewing');
        await waitFor(() => expect(within(screen.getByTestId('within-town-card')).getByText('Ewing Township')).toBeTruthy());
        expect(screen.queryByText(/Moved (to|from)/)).toBeNull();
        expect(screen.queryByTestId('spot-notice')).toBeNull();
    });

    it('a refusal from the front door is shown as it was given', async () => {
        api.createRequest.mockRejectedValueOnce(new Error("That category is not offered at this location. Please choose a category again."));
        const user = userEvent.setup();
        render(<ResidentPortal />);
        await pinAt(user, 'hamilton');
        await user.click(await screen.findByRole('button', { name: /^Pothole/ }));
        await user.type(await screen.findByLabelText(/Description/), 'Deep pothole by the school');
        await user.type(screen.getByLabelText(/^Email/), 'resident@example.com');
        await user.click(screen.getByRole('button', { name: /Submit Request/ }));
        expect(await screen.findByText("That category is not offered at this location. Please choose a category again.")).toBeTruthy();
    });
});

describe('location-first map layers', () => {
    it('loads the pin town\'s layers for the category only on the form, and again for a new town or category', async () => {
        const LAYER = { id: 20000005, name: 'Streetlights', feature_storage: 'inline', service_codes: [],
            geojson: { type: 'FeatureCollection', features: [] } };
        api.getMapLayers.mockImplementation((async (near?: unknown) => (near ? [LAYER] : [])) as any);
        const user = userEvent.setup();
        render(<ResidentPortal />);
        await pinAt(user, 'hamilton');
        await screen.findByRole('button', { name: /^Pothole/ });
        // The town is known, the category is not: nothing yet.
        expect(api.getMapLayers.mock.calls.filter((c: any[]) => c.length && c[0])).toHaveLength(0);

        await user.click(screen.getByRole('button', { name: /^County park/ }));
        await screen.findByRole('heading', { level: 1, name: 'County park' });
        await waitFor(() => expect(api.getMapLayers).toHaveBeenLastCalledWith({ lat: 40.21, lng: -74.68, service_code: 'PARK' }));
        await waitFor(() => {
            const form = state.pickerProps.filter((p) => p.outlineCategory).slice(-1)[0];
            expect(form.outlineLayers).toEqual([LAYER]);
            expect(form.customLayers).toEqual([LAYER]);
        });
        // The home map never gets them.
        expect(state.pickerProps.filter((p) => !p.outlineCategory).every((p) => p.outlineLayers === undefined)).toBe(true);

        await pinAt(user, 'ewing', 'form');
        await waitFor(() => expect(api.getMapLayers).toHaveBeenLastCalledWith({ lat: 40.27, lng: -74.8, service_code: 'PARK' }));
        api.getMapLayers.mockImplementation((async () => []) as any);
    });
});

describe('a town portal (mode off)', () => {
    it('loads its one list, shows Staff Login and never looks up a spot', async () => {
        state.settings = { township_name: 'Testville' };
        render(<ResidentPortal />);
        await screen.findByRole('heading', { level: 1, name: 'How can we help?' });
        await waitFor(() => expect(api.getServices).toHaveBeenCalledWith());
        expect(screen.getByRole('link', { name: 'Staff Login' })).toBeTruthy();
        expect(screen.queryByRole('heading', { name: 'Choose a location' })).toBeNull();
        expect(screen.getByText(/Select a category below to get started/)).toBeTruthy();
        expect(api.resolveLocation).not.toHaveBeenCalled();
        // Its layers as before: the one unscoped list.
        expect(api.getMapLayers).toHaveBeenCalledWith();
        expect(api.getMapLayers.mock.calls.every((c: any[]) => c.length === 0 || c[0] === undefined)).toBe(true);
    });
});
