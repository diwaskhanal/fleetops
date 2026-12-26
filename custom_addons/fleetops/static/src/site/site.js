/** @odoo-module **/
/* Movement on the public pages. Without this file, or with "reduce motion" switched on, everything is simply there. */

function markMenu() {
    const here = location.pathname.replace(/^\/home$/, "/").replace(/(.)\/$/, "$1");
    for (const link of document.querySelectorAll("header .navbar .nav-link[href]")) {
        const target = new URL(link.href, location.href);
        const on = target.origin === location.origin && target.pathname === here;
        link.classList.toggle("active", on);
        if (on) {
            link.setAttribute("aria-current", "page");
        }
    }
}

function revealOnScroll() {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches || !("IntersectionObserver" in window)) {
        return;
    }
    const parts = document.querySelectorAll(
        ".fos-section h2, .fos-route, .fos-pair > *, .fos-prices > *, .fos-values > *, .fos-services section, .fos details, .fo-plan, .fos-end .container"
    );
    const watcher = new IntersectionObserver((entries) => {
        entries.filter((e) => e.isIntersecting).forEach((entry, i) => {
            entry.target.style.transitionDelay = `${Math.min(i, 5) * 80}ms`;
            entry.target.classList.add("fos-seen");
            watcher.unobserve(entry.target);
            // Afterwards the element is free again for its own hover effect.
            setTimeout(() => {
                entry.target.classList.remove("fos-wait", "fos-seen");
                entry.target.style.transitionDelay = "";
            }, 1500);
        });
    }, { rootMargin: "0px 0px -8% 0px" });
    for (const part of parts) {
        if (part.getBoundingClientRect().top > innerHeight * 0.92) {
            part.classList.add("fos-wait");
            watcher.observe(part);
        }
    }
}

function start() {
    markMenu();
    if (!document.body.classList.contains("editor_enable")) {
        revealOnScroll();
    }
}
if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
} else {
    start();
}

/* The demo signs in with one click. The buttons only exist in the demo database. */
document.addEventListener("click", (ev) => {
    const button = ev.target.closest?.("[data-fo-demo]");
    const form = button && document.querySelector("form.oe_login_form");
    if (form) {
        form.elements.login.value = button.dataset.foDemo;
        form.elements.password.value = button.dataset.foWord;
        form.requestSubmit(form.querySelector(".oe_login_buttons [type=submit]"));
    }
});
