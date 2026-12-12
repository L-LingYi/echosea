/** @type {import('tailwindcss').Config} */
export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: [
          '"MiSans"',
          '"PingFang SC"',
          "-apple-system",
          "BlinkMacSystemFont",
          '"SF Pro Text"',
          '"Helvetica Neue"',
          "sans-serif",
        ],
      },
      colors: {
        canvas: {
          light: "#F5F5F7",
          dark: "#09090B",
        },
        surface: {
          light: "#FFFFFF",
          dark: "#141417",
        },
      },
      borderRadius: {
        card: "22px",
        "card-lg": "24px",
        inner: "14px",
      },
    },
  },
  plugins: [],
};
