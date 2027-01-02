const paths = {
  home: "M3 3h7v9H3zM14 3h7v5h-7zM3 16h7v5H3zM14 12h7v9h-7z",
  orgs: "M4 21V5l11-3v19M15 9h5v12M2 21h20M8 8h3M8 12h3M8 16h3",
  users:
    "M2 20v-2a5 5 0 0 1 5-5h4a5 5 0 0 1 5 5v2M13 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0M17 4a4 4 0 0 1 0 7M18 14q4 1 4 6",
  user: "M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0M4 21v-1a7 6 0 0 1 7-6h2a7 6 0 0 1 7 6v1",
  roles: "M12 2 3 6v5q0 7 9 11 9-4 9-11V6zM8 12l3 3 5-6",
  devices: "M11 17H4q-2 0-2-2V6q0-2 2-2h13q2 0 2 2v1M6 20h5M9 17v3M15 10h7v11h-7zM18 18h1",
  quota: "M3 18a10 10 0 1 1 18 0H3ZM12 15l5-6M6 12h1M9 8l.5 1M13 7v1",
  reports: "M3 3v18h18M8 16v-5m5 5V5m5 11V8",
  approvals: "M8 5H4v16h16V5h-4M8 3h8v4H8zM8 14l3 3 5-6",
  credentials: "M13 14a6 6 0 1 1 1 2l-5 5H3v-5l8-8M16 8h.1",
  models: "M12 2 3 7v10l9 5 9-5V7zM3 7l9 5 9-5M12 12v10",
  context: "M4 5h16v5H4zM4 14h16v5H4zM7 7.5h.1M7 16.5h.1",
  presets: "M5 3h14v18H5zM9 8h6M9 12h6M9 16h4",
  skills: "M12 3l8 4.5v9L12 21l-8-4.5v-9zM12 12l8-4.5M12 12v9M12 12L4 7.5",
  "client-versions": "M4 7h11v9H4zM15 11h3l3 3v2h-6zM7 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4M18 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4",
  access: "M12 15a4 4 0 1 1-8 0 4 4 0 0 1 8 0M11 15h10M18 15v3M21 15v3",
  audit: "M19 12V3H4v18h8M8 7h7M8 11h4M19 16a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0M18 19l3 3",
  license: "M19 9a7 7 0 1 1-14 0 7 7 0 1 1 14 0M8 15l-1 7 5-3 5 3-1-7M9 9l2 2 4-4",
  menu: "M3 5h18M3 12h18M3 19h18",
  close: "M5 5l14 14M5 19 19 5",
  lock: "M5 10h14v11H5zM8 10V7a4 4 0 0 1 8 0v3M12 14v3",
  logout: "M11 3H4v18h7M10 12h12m-5-5 5 5-5 5",
  arrow: "M4 12h16m-6-6 6 6-6 6",
  next: "m9 6 6 6-6 6",
  refresh: "M20 5v5h-5M4 19v-5h5M4 9a8.5 8.5 0 0 1 16 1M20 15a8.5 8.5 0 0 1-16-1",
  empty: "M3 13l4-9h10l4 9v7H3zM3 13h5l2 3h4l2-3h5",
  eye: "M2 12Q12-4 22 12 12 28 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  hidden: "M3 3l18 18M7 7a19 19 0 0 0-5 5q6 10 14 6M10 5q7-1 12 7l-3 4",
  plus: "M12 4v16M4 12h16",
  "service-accounts": "M5 8h14v10H5zM9 12h.1M15 12h.1M9 15h6M12 4v4M8 18v2M16 18v2",
  developer: "M8 7l-5 5 5 5M16 7l5 5-5 5M13 5l-2 14",
  "resource-grants": "M12 3l8 4v6c0 4-3.5 6.5-8 8-4.5-1.5-8-4-8-8V7zM9 12l2 2 4-4",
  upload: "M12 16V3M6 9l6-6 6 6M4 15v6h16v-6",
  search: "M10.5 18a7.5 7.5 0 1 1 0-15 7.5 7.5 0 0 1 0 15M21 21l-4.8-4.8",
  agents: "M12 4a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7M5 20v-1a6 6 0 0 1 6-5h2a6 6 0 0 1 6 5v1",
  policy: "M6 3h9l5 5v13H6zM15 3v5h5M9 13h6M9 17h6",
  candidates: "M4 6h9M4 12h9M4 18h9M17 5l2 2 3-3M17 12l2 2 3-3M17 19l2 2 3-3",
  notifications: "M6 17v-6a6 6 0 1 1 12 0v6l2 2H4zM10 21h4",
  "user-keys": "M15 7a4 4 0 1 1-3.5 6L4 20.5H2v-2.5l6.5-6.5A4 4 0 0 1 15 7M16 8h.1",
};

export type Glyph = keyof typeof paths;

export function Icon({ name }: { name: Glyph }) {
  return (
    <svg
      className="icon"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={paths[name]} />
    </svg>
  );
}
