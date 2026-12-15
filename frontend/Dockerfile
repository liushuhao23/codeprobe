FROM node:24.13.0-bookworm-slim
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build
ENV API_TARGET=http://backend:8000
CMD ["npm", "exec", "--", "vite", "preview", "--host", "0.0.0.0", "--port", "4173", "--strictPort"]
