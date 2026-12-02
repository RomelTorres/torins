// The Torins website: https://romeltorres.github.io/torins/ (GitHub Pages, .github/workflows/pages.yml)
import starlight from "@astrojs/starlight";
import { defineConfig } from "astro/config";

export default defineConfig({
  site: "https://romeltorres.github.io",
  base: "/torins",
  integrations: [
    starlight({
      title: "Torins",
      description: "Your house in 3D, built from its floor plans and photos by the AI agent you already use.",
      logo: { src: "./src/assets/torins-mark.png", alt: "Torins" },
      favicon: "/favicon.png",
      social: [{ icon: "github", label: "GitHub", href: "https://github.com/RomelTorres/torins" }],
      editLink: { baseUrl: "https://github.com/RomelTorres/torins/edit/main/site/" },
      customCss: ["@fontsource-variable/inter", "./src/styles/torins.css"],
      defaultLocale: "root",
      locales: {
        root: { label: "English", lang: "en" },
        de: { label: "Deutsch", lang: "de" },
        es: { label: "Español", lang: "es" },
      },
      sidebar: [
        { label: "Start here", translations: { de: "Erste Schritte", es: "Primeros pasos" }, items: ["install", "getting-started"] },
        { label: "Guides", translations: { de: "Anleitungen", es: "Guías" }, items: [{ autogenerate: { directory: "guides" } }] },
        { label: "Reference", translations: { de: "Referenz", es: "Referencia" }, items: [{ autogenerate: { directory: "reference" } }] },
        { label: "About", translations: { de: "Über", es: "Acerca de" }, items: ["about"] },
      ],
      head: [
        { tag: "meta", attrs: { property: "og:image", content: "https://romeltorres.github.io/torins/media/ask.jpg" } },
      ],
    }),
  ],
});
