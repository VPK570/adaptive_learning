import type { MetadataRoute } from 'next';

/** Lets a phone or laptop install the site as an app. */
export default function manifest(): MetadataRoute.Manifest {
  return {
    name: 'Vbook LM',
    short_name: 'Vbook LM',
    description: 'A tutor that has read your course notes.',
    start_url: '/',
    display: 'standalone',
    background_color: '#17402f',
    theme_color: '#17402f',
    icons: [{ src: '/icon.svg', sizes: 'any', type: 'image/svg+xml' }],
  };
}
