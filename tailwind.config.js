// Built ahead of time into static/css/tailwind.css by scripts/build_tailwind.sh (Tailwind CLI v3.4.17).
module.exports = {
  darkMode: 'class',
  content: ['./static/**/*.html', './static/**/*.js', './app.py', './modules/**/*.py', './scripts/*.py'],
  theme: {
    extend: {
      fontFamily: {
        serif: ['"Josefin Slab"', 'Georgia', 'serif'],
        sans: ['Inter', '-apple-system', 'system-ui', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'Menlo', 'monospace'],
      },
    },
  },
};
