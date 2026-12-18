/**
 * Bookings ·
 * web/src/main.tsx
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { render } from 'preact';
import { configureUi, startFit } from '@studioapps/ui';
import { App } from './app';
import { BASE, navigate } from './router';
import { startTheme } from './theme';

configureUi({ navigate, prefsPrefix: 'tk_ui_', basePath: BASE });
startTheme();
// Scaled to the window, like AstrologyStudio's Fit to screen; booking pages (which websites
// show inside their own pages) stay at their own size.
startFit({ when: () => !/^\/(book|manage)(\/|$)/.test(location.pathname.slice(BASE.length)) });
render(<App />, document.getElementById('app')!);
