(function() {
    'use strict';

    let heatmapLoaded = false;
    let globalHeatmapData = null;
    let isFetching = false;
    let currentFilteredIds = [];
    let currentFilteredY = [];
    let currentFilteredZ = [];
    let heatmapGeneration = 0; // Newest fetchAndRenderHeatmap() run; an older one draws nothing

    // One-time cleanup: the heatmap is no longer cached in localStorage
    // (the server's disk cache is keyed by fingerprint), so drop old entries.
    try {
        const staleKeys = [];
        for (let i = 0; i < localStorage.length; i++) {
            const key = localStorage.key(i);
            if (key && key.startsWith('nova_heatmap_')) staleKeys.push(key);
        }
        staleKeys.forEach(key => localStorage.removeItem(key));
    } catch (e) { console.warn("LocalStorage cleanup failed", e); }

    // Force Plotly to resize when the browser window changes
    window.addEventListener('resize', function() {
        const plotDiv = document.getElementById('yearly-heatmap-plot');
        if (heatmapLoaded && plotDiv && typeof Plotly !== 'undefined') {
            Plotly.Plots.resize(plotDiv);
        }
    });

    function updateHeatmapFilter() {
        console.log('[heatmap] updateHeatmapFilter called');
        renderHeatmapFromCache();
    }

    // dashboard.js calls this once its rows (window.latestDSOData, which the Show:
    // filter reads) have loaded; nothing to redraw before the heatmap itself has.
    function refreshHeatmapShowFilter() {
        if (globalHeatmapData) renderHeatmapFromCache();
    }

    function _localHeatmapLoaded() {
        return !!(window.NovaAstro && window.NovaDashboardRows && window.NovaHeatmap);
    }

    // Plotly merges rows with equal y labels, so a label that repeats gets its
    // object's name appended. Labels that occur once stay as they are.
    function uniqueRowLabels(labels, ids) {
        const counts = new Map();
        labels.forEach(label => counts.set(label, (counts.get(label) || 0) + 1));
        // Labels that occur once are taken first; a new label never replaces one
        const used = new Set(labels.filter(label => counts.get(label) === 1));
        return labels.map((label, k) => {
            if (counts.get(label) === 1) return label;
            let candidate = `${label} (${ids[k]})`;
            for (let n = 2; used.has(candidate); n++) candidate = `${label} (${ids[k]}) #${n}`;
            used.add(candidate);
            return candidate;
        });
    }

    // Week labels in the page's language, from the chunk dates ('%Y-%m-%d'). A week
    // without a date, or a language Intl rejects, keeps the chunk's own label.
    function localizedWeekLabels(labels, dates) {
        let format;
        try {
            format = new Intl.DateTimeFormat(document.documentElement.lang || 'en',
                { month: 'short', day: 'numeric', timeZone: 'UTC' });
        } catch (e) {
            return labels;
        }
        return labels.map((label, k) => {
            const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec((dates && dates[k]) || '');
            return m ? format.format(Date.UTC(+m[1], +m[2] - 1, +m[3])) : label;
        });
    }

    function heatmapHoverTemplate() {
        return `<b>%{y}</b><br>${window.t('heatmap_week')} %{x}<br><span style="color:#7aafc0;font-weight:600">${window.t('heatmap_score')} %{z:.0f}/100</span><extra></extra>`;
    }

    function fetchAndRenderHeatmap() {
        const plotDiv = document.getElementById('yearly-heatmap-plot');
        const loadingDiv = document.getElementById("heatmap-loading");
        const progressBar = document.getElementById("heatmap-progress-bar");
        const loadingText = document.getElementById("heatmap-loading-text");

        const currentLoc = sessionStorage.getItem('selectedLocation') || '';

        // 1. If in memory and location matches, just resize
        if (heatmapLoaded && globalHeatmapData && globalHeatmapData._location === currentLoc) {
            Plotly.Plots.resize(plotDiv);
            return;
        }

        // 2. Check if already fetching (e.g. tab switch)
        if (isFetching) {
            if (loadingDiv) loadingDiv.style.display = "block";
            return;
        }

        // 3. Start Chunked Fetch
        isFetching = true;
        const generation = ++heatmapGeneration;
        plotDiv.innerHTML = "";
        plotDiv.style.height = '';
        if (loadingDiv) loadingDiv.style.display = "block";
        if (progressBar) progressBar.style.width = "0%";

        let totalChunks = 12;
        let completedChunks = 0;

        // One chunk done (fetched or built here): the progress bar and "n of 12"
        const chunkDone = () => {
            completedChunks++;
            const percent = Math.round((completedChunks / totalChunks) * 100);
            if (progressBar) progressBar.style.width = `${percent}%`;
            if (loadingText) loadingText.textContent = window.t('calculating_month')
                .replace('{current}', completedChunks)
                .replace('{total}', totalChunks);
        };

        // Small dismissible notice for partially loaded data. Reuses the
        // existing .translation-banner* classes (theme-aware, no new tokens).
        const showPartialChunkBanner = (failedCount, total) => {
            const existing = document.getElementById('heatmap-partial-banner');
            if (existing) existing.remove();
            const banner = document.createElement('div');
            banner.id = 'heatmap-partial-banner';
            banner.className = 'translation-banner';
            const content = document.createElement('div');
            content.className = 'translation-banner-content';
            const text = document.createElement('span');
            text.className = 'translation-banner-text';
            text.textContent = failedCount === 1
                ? window.t('heatmap_chunks_unavailable_one', { total: total })
                : window.t('heatmap_chunks_unavailable_other', { failed: failedCount, total: total });
            const closeBtn = document.createElement('button');
            closeBtn.className = 'translation-banner-close';
            closeBtn.setAttribute('aria-label', window.t('close'));
            closeBtn.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';
            closeBtn.addEventListener('click', () => banner.remove());
            content.appendChild(text);
            banner.appendChild(content);
            banner.appendChild(closeBtn);
            plotDiv.insertAdjacentElement('beforebegin', banner);
        };

        // The 12 chunks, in order, into one heatmap. A run that a location change or
        // resetHeatmapState() has replaced draws nothing.
        const stitchAndRender = (chunks) => {
            if (generation !== heatmapGeneration) return;

            // Initialize Stitching Structure
            let stitchedData = {
                x: [], y: [], z: [], moon_phases: [], dates: [],
                ids: [], active: [], types: [], cons: [], mags: [], sizes: [], sbs: [],
                _location: currentLoc
            };

            // Filter to successful chunks (original index order preserved)
            const successfulChunks = chunks.filter(data => !data.failed);
            const failedCount = totalChunks - successfulChunks.length;

            if (successfulChunks.length === 0) {
                console.error('[heatmap] all chunks failed to load', chunks);
                isFetching = false;
                if (loadingDiv) loadingDiv.style.display = "none";
                const errorDiv = document.createElement('div');
                errorDiv.style.color = 'red';
                errorDiv.style.textAlign = 'center';
                errorDiv.style.padding = '20px';
                const firstError = chunks.map(c => c.error).find(Boolean);
                // total first: the error text is inserted last, so a '{…}' in it stays as it is
                errorDiv.textContent = window.t('heatmap_all_chunks_failed', { total: totalChunks, error: firstError || window.t('unknown_error') });
                plotDiv.innerHTML = '';
                plotDiv.style.height = '';
                plotDiv.appendChild(errorDiv);
                return;
            }

            // Stitch x-axis columns (concat in chunk order)
            successfulChunks.forEach(data => {
                stitchedData.x = stitchedData.x.concat(data.x);
                stitchedData.dates = stitchedData.dates.concat(data.dates);
                stitchedData.moon_phases = stitchedData.moon_phases.concat(data.moon_phases);
            });
            // Shown labels only; the click goes label -> index -> dates[index]
            stitchedData.x = localizedWeekLabels(stitchedData.x, stitchedData.dates);

            // Metadata (take from last successful chunk — consistent across all)
            const last = successfulChunks[successfulChunks.length - 1];
            // A new array: the chunk's own y stays as the server or nova_heatmap.js made it
            stitchedData.y = uniqueRowLabels(last.y, last.ids);
            stitchedData.ids = last.ids;
            stitchedData.active = last.active;
            stitchedData.types = last.types;
            stitchedData.cons = last.cons;
            stitchedData.mags = last.mags;
            stitchedData.sizes = last.sizes;
            stitchedData.sbs = last.sbs;

            // Stitch z rows from z_chunk arrays (row-by-row concat)
            successfulChunks.forEach((data, chunkIdx) => {
                if (chunkIdx === 0) {
                    // Shallow copy: later in-place row concats must not mutate the fetched chunk
                    stitchedData.z = [...data.z_chunk];
                } else {
                    for (let i = 0; i < data.z_chunk.length; i++) {
                        if (stitchedData.z[i]) {
                            stitchedData.z[i] = stitchedData.z[i].concat(data.z_chunk[i]);
                        }
                    }
                }
            });

            globalHeatmapData = stitchedData;
            isFetching = false;

            if (loadingDiv) loadingDiv.style.display = "none";

            if (failedCount > 0) {
                showPartialChunkBanner(failedCount, totalChunks);
            } else {
                const staleBanner = document.getElementById('heatmap-partial-banner');
                if (staleBanner) staleBanner.remove();
            }

            renderHeatmapFromCache();
        };

        // Stitching or drawing failed (either path)
        const showLoadError = (err) => {
            if (generation !== heatmapGeneration) return;
            console.error(err);
            isFetching = false;
            if (loadingDiv) loadingDiv.style.display = "none";
            const errorDiv = document.createElement('div');
            errorDiv.style.color = 'red';
            errorDiv.style.textAlign = 'center';
            errorDiv.style.padding = '20px';
            errorDiv.textContent = `Error: ${err.message}`;
            plotDiv.innerHTML = '';
            plotDiv.style.height = '';
            plotDiv.appendChild(errorDiv);
        };

        // The server: 12 chunks from /api/get_yearly_heatmap_chunk
        const fetchChunks = () => {
            // One fetch attempt (behavior unchanged from the old inline chain)
            const fetchChunkAttempt = (index) => fetch(`/api/get_yearly_heatmap_chunk?chunk_index=${index}&location_name=${encodeURIComponent(currentLoc)}`)
                .then(res => res.json())
                .then(data => {
                    if (data.error) throw new Error(data.error);
                    chunkDone();
                    return data;
                });

            // Fetch all chunks in parallel. A failed chunk retries once, then
            // resolves to a sentinel instead of rejecting, so Promise.all keeps
            // ordering and array length intact and partial data can still render.
            const chunkPromises = Array.from({ length: totalChunks }, (_, index) => {
                return fetchChunkAttempt(index).catch(err => {
                    console.warn(`[heatmap] chunk ${index} failed, retrying once`, err);
                    return fetchChunkAttempt(index).catch(err2 => {
                        console.error(`[heatmap] chunk ${index} failed after retry`, err2);
                        return { failed: true, chunk_index: index, error: err2 && err2.message ? err2.message : String(err2) };
                    });
                });
            });

            Promise.all(chunkPromises)
                .then(stitchAndRender)
                .catch(showLoadError);
        };

        // The browser: NovaHeatmap (static/js/nova_heatmap.js) on /api/desktop_inputs and
        // /api/desktop_library, one chunk at a time with a yield between them. Any fetch
        // or engine failure drops what it built and asks the server for all 12 chunks.
        const buildChunks = async () => {
            try {
                const [inputsRes, libraryRes] = await Promise.all([
                    fetch(`/api/desktop_inputs?location=${encodeURIComponent(currentLoc)}`),
                    fetch('/api/desktop_library')
                ]);
                if (!inputsRes.ok) throw new Error(`desktop_inputs HTTP ${inputsRes.status}`);
                if (!libraryRes.ok) throw new Error(`desktop_library HTTP ${libraryRes.status}`);
                const inputs = await inputsRes.json();
                const library = await libraryRes.json();
                if (generation !== heatmapGeneration) return;
                if (!inputs.location || inputs.location.name !== currentLoc) throw new Error('desktop_inputs: not this location');

                const context = window.NovaHeatmap.prepare({ inputs: inputs, library: library, nowMs: Date.now() });
                const chunks = [];
                for (let i = 0; i < totalChunks; i++) {
                    await new Promise(resolve => setTimeout(resolve, 0)); // let the progress bar paint
                    if (generation !== heatmapGeneration) return;
                    chunks.push(window.NovaHeatmap.chunk(context, i));
                    chunkDone();
                }
                console.log(`[heatmap] built in the browser: ${context.objects.length} objects`);
                return chunks;
            } catch (e) {
                if (generation !== heatmapGeneration) return;
                console.warn('Client-side heatmap failed, using the server:', e);
                return null;
            }
        };

        if (!_localHeatmapLoaded() || !currentLoc) {
            fetchChunks();
            return;
        }
        buildChunks().then(chunks => {
            if (generation !== heatmapGeneration) return;
            if (chunks) {
                stitchAndRender(chunks);
                return;
            }
            // Start over on the server: nothing built here is kept
            completedChunks = 0;
            if (progressBar) progressBar.style.width = "0%";
            fetchChunks();
        }).catch(showLoadError);
    }

    function renderHeatmapFromCache() {
        const data = globalHeatmapData;
        const plotDiv = document.getElementById('yearly-heatmap-plot');

        // --- Show: menu (dashboard.js), matched by object name: the heatmap's rows
        // are enabled objects, and window.latestDSOData holds every enabled object ---
        const showFilter = typeof window.getShowFilter === 'function' ? window.getShowFilter() : 'all';
        const showByName = new Map();
        if (showFilter !== 'all') {
            (window.latestDSOData || []).forEach(d => {
                showByName.set(String(d.Object), {
                    pinned: window.isPinnedValue(d.ActiveProject),
                    statuses: Array.isArray(d.project_statuses) ? d.project_statuses : [],
                    imaged: window.isImagedRow(d)
                });
            });
        }
        // An object the dashboard rows lack (not loaded yet): the heatmap's own pin flag
        const passesShow = (i) => {
            if (showFilter === 'all') return true;
            const state = showByName.get(String(data.ids[i])) || { pinned: data.active[i] === 1, statuses: [], imaged: null };
            return window.matchesShow(state.pinned, state.statuses, showFilter, state.imaged);
        };
        console.log('[heatmap] renderHeatmapFromCache called, showFilter:', showFilter);
        // ----------------------------------

        // Get Saved View Settings from Global (index.html)
        const mainDropdown = document.getElementById('saved-views-dropdown');
        const selectedViewName = mainDropdown ? mainDropdown.value : '';

        let viewSettings = null;
        if (selectedViewName && window.allSavedViews && window.allSavedViews[selectedViewName]) {
            viewSettings = window.allSavedViews[selectedViewName].settings;
        }

        if (!data || data.error) {
            plotDiv.innerHTML = `<div style="color:red; text-align:center; padding:20px;">${data ? window.escapeHtml(data.error) : window.t('no_data_available')}</div>`;
            plotDiv.style.height = '';
            return;
        }

        // Check match logic
        const checkViewMatch = (i) => {
            if (!viewSettings) return true;

            // Type
            const typeFilter = viewSettings['dso_filter_col_key_Type'];
            if (typeFilter) {
                const cellText = (data.types[i] || "").toLowerCase();
                const filterTerms = typeFilter.toLowerCase().split(/[\s,]+/).filter(t => t.length > 0);
                if (filterTerms.length > 0) {
                    const cellTokens = cellText.split(/[\s,]+/).filter(t => t.length > 0);
                    const match = filterTerms.some(term => cellTokens.some(token => token.includes(term)));
                    if (!match) return false;
                }
            }
            // Constellation
            const conFilter = viewSettings['dso_filter_col_key_Constellation'];
            if (conFilter) {
                if (!(data.cons[i] || "").toLowerCase().includes(conFilter.toLowerCase())) return false;
            }
            // Numeric
            const checkNumeric = (val, filter) => {
                if (!filter) return true;
                if (typeof matchesNumericFilter === 'function') return matchesNumericFilter(val, filter);
                if (filter.startsWith('>')) return val > parseFloat(filter.substring(1));
                if (filter.startsWith('<')) return val < parseFloat(filter.substring(1));
                return true;
            };
            if (!checkNumeric(data.mags[i], viewSettings['dso_filter_col_key_Magnitude'])) return false;
            if (!checkNumeric(data.sizes[i], viewSettings['dso_filter_col_key_Size'])) return false;
            if (!checkNumeric(data.sbs[i], viewSettings['dso_filter_col_key_SB'])) return false;

            return true;
        };

        let filteredY = [];
        let filteredZ = [];
        let filteredIds = [];

        // Count active/inactive for debugging
        let activeCount = 0;
        let inactiveCount = 0;
        if (data.active) {
            data.active.forEach(a => {
                if (a === 1) activeCount++;
                else inactiveCount++;
            });
        }
        console.log('[heatmap] Active counts: active=', activeCount, 'inactive=', inactiveCount, 'showFilter=', showFilter);

        for(let i=0; i < data.y.length; i++) {
            if (!passesShow(i)) continue;
            if (!checkViewMatch(i)) continue;

            filteredY.push(data.y[i]);
            filteredZ.push(data.z[i]);
            filteredIds.push(data.ids[i]);
        }

        console.log('[heatmap] Filtered results: total=', data.y.length, 'filtered=', filteredY.length);

        if (filteredY.length === 0) {
             plotDiv.innerHTML = `<div style="color:#666; text-align:center; padding:20px; padding-top:100px; font-size: 1.2em;">${window.t('no_projects_found')}</div>`;
             plotDiv.style.height = '';
             return;
        } else {
            plotDiv.innerHTML = "";
        }

        currentFilteredIds = filteredIds;
        currentFilteredY = filteredY;
        currentFilteredZ = filteredZ;

        // Moon Overlays
        const shapes = [];
        if (data.moon_phases) {
            data.moon_phases.forEach((phase, index) => {
                if (phase > 80) {
                    shapes.push({
                        type: 'rect',
                        xref: 'x',
                        yref: 'paper',
                        x0: index - 0.5,
                        x1: index + 0.5,
                        y0: 0,
                        y1: 1,
                        fillcolor: 'rgba(255, 255, 255, 0.01)',
                        line: { width: 0 },
                        layer: 'above'
                    });
                }
            });
        }

        const theme = document.documentElement.dataset.theme || 'light';

        const lightFallbacks = {
            '--heatmap-scale-0': 'rgba(0,0,0,0.02)',
            '--heatmap-scale-10': 'rgba(122,175,192,0.15)',
            '--heatmap-scale-30': 'rgba(122,175,192,0.35)',
            '--heatmap-scale-60': 'rgba(122,175,192,0.55)',
            '--heatmap-scale-80': '#7aafc0',
            '--heatmap-scale-100': '#4a8fa0'
        };
        const darkFallbacks = {
            '--heatmap-scale-0': 'rgba(255,255,255,0.02)',
            '--heatmap-scale-10': 'rgba(122,175,192,0.15)',
            '--heatmap-scale-30': 'rgba(122,175,192,0.35)',
            '--heatmap-scale-60': 'rgba(122,175,192,0.55)',
            '--heatmap-scale-80': '#7aafc0',
            '--heatmap-scale-100': '#a8d4e0'
        };
        const fallbacks = theme === 'dark' ? darkFallbacks : lightFallbacks;

        const novaColorScale = [
            [0.0, (window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--heatmap-scale-0', fallbacks['--heatmap-scale-0']) : fallbacks['--heatmap-scale-0']],
            [0.1, (window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--heatmap-scale-10', fallbacks['--heatmap-scale-10']) : fallbacks['--heatmap-scale-10']],
            [0.3, (window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--heatmap-scale-30', fallbacks['--heatmap-scale-30']) : fallbacks['--heatmap-scale-30']],
            [0.6, (window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--heatmap-scale-60', fallbacks['--heatmap-scale-60']) : fallbacks['--heatmap-scale-60']],
            [0.8, (window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--heatmap-scale-80', fallbacks['--heatmap-scale-80']) : fallbacks['--heatmap-scale-80']],
            [1.0, (window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--heatmap-scale-100', fallbacks['--heatmap-scale-100']) : fallbacks['--heatmap-scale-100']]
        ];

        const trace = {
            z: filteredZ,
            x: data.x,
            y: filteredY,
            type: 'heatmap',
            colorscale: novaColorScale,
            showscale: false,
            xgap: 2,
            ygap: 2,
            hovertemplate: heatmapHoverTemplate()
        };

        const calculatedHeight = Math.max(600, filteredY.length * 15);

        const layout = {
            height: calculatedHeight,
            xaxis: {
                title: '',
                side: 'top',
                tickangle: -90,
                fixedrange: true,
                tickfont: { size: 11, color: (window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--text-secondary', '#555') : '#555' },
                gridcolor: theme === 'dark' ? 'rgba(255,255,255,0.08)' : 'rgba(0,0,0,0.08)'
            },
            yaxis: {
                automargin: true,
                fixedrange: true,
                tickfont: { size: 11, color: (window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--text-primary', '#333') : '#333' },
                gridcolor: theme === 'dark' ? 'rgba(255,255,255,0.08)' : 'rgba(0,0,0,0.08)'
            },
            dragmode: false,
            margin: { l: 180, r: 20, b: 20, t: 100 },
            shapes: shapes,
            paper_bgcolor: theme === 'dark' ? '#121212' : '#ffffff',
            plot_bgcolor: theme === 'dark' ? '#1e1e1e' : '#ffffff'
        };

        const config = {
            responsive: true,
            displayModeBar: false
        };

        loadPlotly().then(() => {
            plotDiv.style.height = calculatedHeight + 'px';
            Plotly.newPlot(plotDiv, [trace], layout, config).then(() => {
                heatmapLoaded = true;
                plotDiv.removeAllListeners('plotly_click');
                plotDiv.on('plotly_click', function(evt){
                    if(evt.points && evt.points.length > 0) {
                        const point = evt.points[0];
                        const yIndex = currentFilteredY.indexOf(point.y);
                        const xIndex = globalHeatmapData.x.indexOf(point.x);

                        if (yIndex !== -1 && xIndex !== -1) {
                            const objectId = currentFilteredIds[yIndex];
                            if (globalHeatmapData.dates && globalHeatmapData.dates[xIndex]) {
                                const dateStr = globalHeatmapData.dates[xIndex];
                                const [year, month, day] = dateStr.split('-');
                                const currentLoc = sessionStorage.getItem('selectedLocation');
                                const locParam = currentLoc ? `&location=${encodeURIComponent(currentLoc)}` : '';
                                window.location.assign(`/graph_dashboard/${encodeURIComponent(objectId)}?tab=chart&year=${year}&month=${month}&day=${day}${locParam}`);
                            }
                        }
                    }
                });
            }).catch(function(err) {
                plotDiv.innerHTML = `<div style="color:orange; text-align:center; padding:20px;">${window.t('plotly_not_loaded')}</div>`;
                plotDiv.style.height = '';
                console.error(err);
            });
        }).catch(function(err) {
            plotDiv.innerHTML = `<div style="color:orange; text-align:center; padding:20px;">${window.t('plotly_not_loaded')}</div>`;
            plotDiv.style.height = '';
            console.error(err);
        });
    }

    function resetHeatmapState() {
        heatmapGeneration++; // a run still going draws nothing
        heatmapLoaded = false;
        globalHeatmapData = null;
        isFetching = false;
        const plotDiv = document.getElementById('yearly-heatmap-plot');
        if(plotDiv) plotDiv.innerHTML = "";
    }

    // Expose functions needed by other scripts
    window.updateHeatmapFilter = updateHeatmapFilter;
    window.refreshHeatmapShowFilter = refreshHeatmapShowFilter;
    window.fetchAndRenderHeatmap = fetchAndRenderHeatmap;
    window.resetHeatmapState = resetHeatmapState;
    // The two label helpers, for tests/test_heatmap_labels.py
    window._heatmapLabels = { uniqueRowLabels: uniqueRowLabels, localizedWeekLabels: localizedWeekLabels };

    // ============================================
    // THEME INTEGRATION
    // ============================================

    /**
     * Update legend text based on current theme
     */
    function updateHeatmapLegendText() {
        const isDark = window.stylingUtils && window.stylingUtils.isDarkTheme
            ? window.stylingUtils.isDarkTheme()
            : false;

        const legendText = document.getElementById('heatmap-legend-text');
        if (legendText) {
            const fullMoonText = legendText.dataset.textFullMoon || 'Vertical bands = Full Moon';
            const bestDarkText = legendText.dataset.textBestDark || 'Darker teal = Best visibility';
            const bestBrightText = legendText.dataset.textBestBright || 'Brighter teal = Best visibility';
            const clickDetailsText = legendText.dataset.textClickDetails || 'Click any cell to view details';
            const qualityText = isDark ? bestBrightText : bestDarkText;
            legendText.textContent = `* ${fullMoonText}. ${qualityText}. ${clickDetailsText}.`;
        }
    }

    /**
     * Update heatmap with theme-aware colors
     * Re-renders the heatmap with new background and text colors
     */
    function updateHeatmapForTheme() {
        // Update legend text first
        updateHeatmapLegendText();

        if (!globalHeatmapData || !currentFilteredY) return;

        const isDark = window.stylingUtils && window.stylingUtils.isDarkTheme
            ? window.stylingUtils.isDarkTheme()
            : false;

        // Theme-aware background colors (transparent for plot area)
        const plotBgColor = isDark ? '#1e1e1e' : '#ffffff';
        const paperBgColor = isDark ? '#121212' : '#ffffff';
        const textColor = isDark ? '#e0e0e0' : '#333';
        const tickColor = isDark ? '#b0b0b0' : '#666';

        // Update color scale for heatmap (uses CSS variables that change with theme)
        const novaColorScale = [
            [0.0, (window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--heatmap-scale-0', 'rgba(255,255,255,0.02)') : 'rgba(255,255,255,0.02)'],
            [0.1, (window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--heatmap-scale-10', 'rgba(122,175,192,0.15)') : 'rgba(122,175,192,0.15)'],
            [0.3, (window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--heatmap-scale-30', 'rgba(122,175,192,0.35)') : 'rgba(122,175,192,0.35)'],
            [0.6, (window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--heatmap-scale-60', 'rgba(122,175,192,0.55)') : 'rgba(122,175,192,0.55)'],
            [0.8, (window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--heatmap-scale-80', '#7aafc0') : '#7aafc0'],
            [1.0, (window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--heatmap-scale-100', '#a8d4e0') : '#a8d4e0']
        ];

        const trace = {
            z: currentFilteredZ,
            x: globalHeatmapData.x,
            y: currentFilteredY,
            type: 'heatmap',
            colorscale: novaColorScale,
            showscale: false,
            xgap: 2,
            ygap: 2,
            hovertemplate: heatmapHoverTemplate()
        };

        const calculatedHeight = Math.max(600, currentFilteredY.length * 15);

        const layout = {
            height: calculatedHeight,
            xaxis: {
                title: '',
                side: 'top',
                tickangle: -90,
                fixedrange: true,
                tickfont: { size: 11, color: tickColor },
                gridcolor: isDark ? 'rgba(255,255,255,0.08)' : 'rgba(0,0,0,0.08)'
            },
            yaxis: {
                automargin: true,
                fixedrange: true,
                tickfont: { size: 11, color: textColor },
                gridcolor: isDark ? 'rgba(255,255,255,0.08)' : 'rgba(0,0,0,0.08)'
            },
            dragmode: false,
            margin: { l: 180, r: 20, b: 20, t: 100 },
            paper_bgcolor: paperBgColor,
            plot_bgcolor: plotBgColor
        };

        const config = {
            responsive: true,
            displayModeBar: false
        };

        const plotDiv = document.getElementById('yearly-heatmap-plot');
        if (!plotDiv) return;

        return loadPlotly().then(() => {
            // Re-plot the heatmap with new theme colors
            plotDiv.style.height = calculatedHeight + 'px';
            return Plotly.newPlot(plotDiv, [trace], layout, config).then(() => {
                // Re-attach click listener
                plotDiv.removeAllListeners('plotly_click');
                plotDiv.on('plotly_click', function(evt){
                    if(evt.points && evt.points.length > 0) {
                        const point = evt.points[0];
                        const yIndex = currentFilteredY.indexOf(point.y);
                        const xIndex = globalHeatmapData.x.indexOf(point.x);

                        if (yIndex !== -1 && xIndex !== -1) {
                            const objectId = currentFilteredIds[yIndex];
                            if (globalHeatmapData.dates && globalHeatmapData.dates[xIndex]) {
                                const dateStr = globalHeatmapData.dates[xIndex];
                                const [year, month, day] = dateStr.split('-');
                                const currentLoc = sessionStorage.getItem('selectedLocation');
                                const locParam = currentLoc ? `&location=${encodeURIComponent(currentLoc)}` : '';
                                window.location.assign(`/graph_dashboard/${encodeURIComponent(objectId)}?tab=chart&year=${year}&month=${month}&day=${day}${locParam}`);
                            }
                        }
                    }
                });
            }).catch(function(err) {
                plotDiv.innerHTML = `<div style="color:orange; text-align:center; padding:20px;">${window.t('plotly_not_loaded')}</div>`;
                plotDiv.style.height = '';
                console.error(err);
            });
        }).catch(function(err) {
            plotDiv.innerHTML = `<div style="color:orange; text-align:center; padding:20px;">${window.t('plotly_not_loaded')}</div>`;
            plotDiv.style.height = '';
            console.error(err);
        });
    }

    // Register theme change callback
    if (window.stylingUtils && window.stylingUtils.onThemeChange) {
        window.stylingUtils.onThemeChange(function(event) {
            console.log('[heatmap_section.js] Theme changed to:', event.detail.theme);
            updateHeatmapForTheme();
        });

        // Initial legend text update (happens immediately, doesn't need heatmap data)
        updateHeatmapLegendText();

        // Initial heatmap update when stylingUtils is available
        // Wait a bit for heatmap to be initialized
        setTimeout(updateHeatmapForTheme, 100);
    }

    // ============================================
    // END THEME INTEGRATION
    // ============================================

    // Expose theme update function for external calls
    window.updateHeatmapForTheme = updateHeatmapForTheme;
    window.updateHeatmapLegendText = updateHeatmapLegendText;

})();

