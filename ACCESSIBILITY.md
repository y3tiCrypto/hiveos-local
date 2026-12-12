# Accessibility Statement

The **HiveOS Local GPU Manager (`hiveos-local`)** project is committed to making both the local rig dashboard and the Fleet Manager usable and accessible for all operators, including users relying on keyboard navigation, high-contrast themes, and assistive technologies.

---

## Accessibility Measures

We work to maintain alignment with **WCAG 2.1 Level AA** practices across the web interfaces:

* **Theme & Contrast Options**: Includes both dark and light themes (`data-bs-theme`) with high-contrast status indicators and readable monospace telemetry badges.
* **Keyboard Navigation**: Interactive forms, modals, login overlays, and confirmation inputs support keyboard focus and submission (including `Enter` submission and `Escape` modal dismissal via Bootstrap 5).
* **Semantic Structure & ARIA**: Dashboards use semantic landmarks (`<header>`, `<section>`, `<footer>`), labeled form inputs (`<label for="...">`), accessible status alerts (`role="alert"`, `aria-live="assertive"`), and descriptive `aria-label` attributes on icon-only controls.
* **Offline Consistency**: Bundling Bootstrap 5 and Bootstrap Icons locally ensures visual hierarchy, focus outlines, and interactive feedback remain intact even during total internet outages.

---

## Known Limitations

* Live terminal log modals (`#minerLogModal` and `#diagModal`) stream raw monospace text from Linux miners and `dmesg`, which may contain non-semantic formatting produced directly by third-party mining software.
* Progress bars for GPU temperature and fan speed convey status using both numeric labels (`°C`, `%`) and ARIA value attributes (`aria-valuenow`, `aria-valuemin`, `aria-valuemax`), though color-only emphasis is also used for thermal warnings.

---

## Reporting Accessibility Barriers

If you encounter any accessibility barrier when using the rig dashboard or Fleet Manager, please open an issue on GitHub using our [Issue Templates](.github/ISSUE_TEMPLATE/) and include:

1. Which page or modal you were using (Rig Dashboard or Fleet Manager).
2. The browser, operating system, and assistive technology (if any) used.
3. A brief description of the barrier and how it affected your workflow.

We will prioritize resolving reported accessibility issues alongside functional and security updates.
