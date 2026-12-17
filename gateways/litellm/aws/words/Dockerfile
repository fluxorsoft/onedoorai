# The door's log router when a team keeps the words of its calls (capture): AWS for Fluent Bit, pinned by digest, with
# the routing below. ECS FireLens runs it beside the door. Built and pushed by clouds/aws/scripts/deploy.sh (CAPTURE=on):
#   docker build -t <registry>/<name>/words gateways/litellm/aws/words
FROM public.ecr.aws/aws-observability/aws-for-fluent-bit:2.34.3.20261204@sha256:44edd64a6ae38f987216ea4b96192d253037572ade1a9a80f875b464df786918
COPY words-filter.conf words.conf /fluent-bit/etc/
