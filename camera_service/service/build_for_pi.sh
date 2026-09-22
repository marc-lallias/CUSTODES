docker buildx build --platform linux/arm64 -t camera-node:arm64 --load ./pi
docker save camera-node:arm64 | gzip | ssh marc@100.96.246.53 'gunzip | docker load'
