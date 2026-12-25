variable "customer" {
  description = "Short name of the customer this copy is deployed for, e.g. prairie-pumps."
  type        = string
  validation {
    condition     = can(regex("^[a-z0-9-]{3,30}$", var.customer))
    error_message = "Use 3-30 lowercase letters, digits or dashes."
  }
}
variable "region" {
  type    = string
  default = "us-east-1"
}
variable "account_id" {
  description = "The customer's AWS account id (used to name exact resources in the access policy)."
  type        = string
}
variable "bedrock_model_id" {
  description = "The one Bedrock model the app may call."
  type        = string
  default     = "anthropic.claude-3-5-haiku-20241022-v1:0"
}
variable "app_principal" {
  description = "Who runs the app, e.g. ecs-tasks.amazonaws.com."
  type        = string
  default     = "ecs-tasks.amazonaws.com"
}
variable "alarm_email" {
  type    = string
  default = ""
}
variable "aws_endpoint" {
  description = "Testing only: a local AWS emulator address."
  type        = string
  default     = ""
}
