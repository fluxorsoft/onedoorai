# The door's address: an internal Application Load Balancer, HTTPS only, in the private subnets. Its certificate comes
# from the platform's own certificate authority (made here, as the Google Cloud edition's trial CA; imported into ACM,
# so there is no Private CA fee). Apps trust the CA (output door_ca_pem, LLM_CA_PEM). The CA's key is in the state, as
# on Google Cloud; replace both with your own certificate for production (certificate_arn).

variable "certificate_arn" {
  type        = string
  default     = null
  description = "Your own ACM certificate for door.<domain>; none: the platform's own CA makes one"
}

# P-256: ACM imports ECDSA keys on P-256 and P-384 only (the tls provider's default curve, P-224, is refused: live test 1)
resource "tls_private_key" "ca" {
  count       = var.certificate_arn == null ? 1 : 0
  algorithm   = "ECDSA"
  ecdsa_curve = "P256"
}

resource "tls_self_signed_cert" "ca" {
  count                 = var.certificate_arn == null ? 1 : 0
  private_key_pem       = tls_private_key.ca[0].private_key_pem
  is_ca_certificate     = true
  validity_period_hours = 24 * 365 * 5
  allowed_uses          = ["cert_signing", "crl_signing"]
  subject {
    common_name  = "${var.name} private CA"
    organization = "OneDoorAI"
  }
}

resource "tls_private_key" "door" {
  count       = var.certificate_arn == null ? 1 : 0
  algorithm   = "ECDSA"
  ecdsa_curve = "P256"
}

resource "tls_cert_request" "door" {
  count           = var.certificate_arn == null ? 1 : 0
  private_key_pem = tls_private_key.door[0].private_key_pem
  dns_names       = ["door.${var.domain}", "dashboard.${var.domain}", "keydesk.${var.domain}", "dev.${var.domain}"]
  subject {
    common_name = "door.${var.domain}"
  }
}

resource "tls_locally_signed_cert" "door" {
  count                 = var.certificate_arn == null ? 1 : 0
  cert_request_pem      = tls_cert_request.door[0].cert_request_pem
  ca_private_key_pem    = tls_private_key.ca[0].private_key_pem
  ca_cert_pem           = tls_self_signed_cert.ca[0].cert_pem
  validity_period_hours = 24 * 397
  early_renewal_hours   = 24 * 30
  allowed_uses          = ["digital_signature", "server_auth"]
}

variable "certificate_wait" {
  type        = string
  default     = "60s"
  description = "How long a new certificate waits before ACM sees it. ACM refuses a certificate whose start is later than its own clock (\"valid in the future\"), and the certificate starts at the clock of the machine running Terraform: a clock a few seconds fast fails the import. \"0s\" where clocks are known to be right."
}

# only when the door's certificate is made or replaced
resource "time_sleep" "certificate" {
  count           = var.certificate_arn == null ? 1 : 0
  create_duration = var.certificate_wait
  triggers        = { certificate = sha256(tls_locally_signed_cert.door[0].cert_pem) }
}

resource "aws_acm_certificate" "door" {
  count             = var.certificate_arn == null ? 1 : 0
  private_key       = tls_private_key.door[0].private_key_pem
  certificate_body  = tls_locally_signed_cert.door[0].cert_pem
  certificate_chain = tls_self_signed_cert.ca[0].cert_pem
  depends_on        = [time_sleep.certificate]
  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_lb" "this" {
  name                       = var.name
  internal                   = true
  load_balancer_type         = "application"
  subnets                    = [for s in aws_subnet.private : s.id]
  security_groups            = [aws_security_group.this["alb"].id]
  drop_invalid_header_fields = true
  idle_timeout               = 600 # long answers, streamed or not
  enable_deletion_protection = var.deletion_protection
}

resource "aws_lb_target_group" "door" {
  name                 = "${var.name}-door"
  port                 = 8080
  protocol             = "HTTP"
  target_type          = "ip"
  vpc_id               = aws_vpc.this.id
  deregistration_delay = 30
  health_check {
    path                = "/health/liveliness"
    matcher             = "200"
    interval            = 15
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
}

resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.this.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = coalesce(var.certificate_arn, try(aws_acm_certificate.door[0].arn, null))
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.door.arn
  }
}
