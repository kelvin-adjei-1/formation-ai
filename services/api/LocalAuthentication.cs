using System.Security.Claims;
using System.Security.Cryptography;
using System.Text;
using Microsoft.AspNetCore.Authentication;
using Microsoft.AspNetCore.Authentication.Cookies;
using Microsoft.AspNetCore.RateLimiting;

/// <summary>Local development sign-in credentials.</summary>
sealed record LoginRequest(string? Password);

static class LocalAuthentication
{
    public const string OwnerId = "local-user";

    public static void ConfigureLocalAuthentication(this WebApplicationBuilder builder)
    {
        var password = builder.Configuration["LOCAL_LOGIN_PASSWORD"];
        if (string.IsNullOrEmpty(password) || password.Length < 16)
            throw new InvalidOperationException("Set LOCAL_LOGIN_PASSWORD to at least 16 characters for local sign-in.");

        builder.Services.AddAuthentication(CookieAuthenticationDefaults.AuthenticationScheme).AddCookie(options =>
        {
            options.Cookie.Name = "formationai-session";
            options.Cookie.HttpOnly = true;
            options.Cookie.SameSite = SameSiteMode.Strict;
            options.Cookie.SecurePolicy = CookieSecurePolicy.SameAsRequest;
            options.ExpireTimeSpan = TimeSpan.FromHours(8);
            options.SlidingExpiration = false;
            options.Events.OnRedirectToLogin = ctx => { ctx.Response.StatusCode = 401; return Task.CompletedTask; };
            options.Events.OnRedirectToAccessDenied = ctx => { ctx.Response.StatusCode = 403; return Task.CompletedTask; };
        });
        builder.Services.AddAuthorization();
        builder.Services.AddRateLimiter(options =>
        {
            options.RejectionStatusCode = StatusCodes.Status429TooManyRequests;
            options.AddFixedWindowLimiter("login", limiter =>
            {
                limiter.PermitLimit = 5;
                limiter.Window = TimeSpan.FromMinutes(1);
                limiter.QueueLimit = 0;
            });
        });
    }

    public static void MapLocalAuthentication(this WebApplication app)
    {
        app.MapPost("/api/session", async (LoginRequest request, HttpContext context, IConfiguration config) =>
        {
            var expected = config["LOCAL_LOGIN_PASSWORD"]!;
            var supplied = request.Password is { Length: <= 1024 } ? request.Password : "";
            var valid = CryptographicOperations.FixedTimeEquals(
                SHA256.HashData(Encoding.UTF8.GetBytes(supplied)),
                SHA256.HashData(Encoding.UTF8.GetBytes(expected)));
            if (!valid) return Results.Unauthorized();
            var identity = new ClaimsIdentity([new Claim(ClaimTypes.NameIdentifier, OwnerId)],
                CookieAuthenticationDefaults.AuthenticationScheme);
            await context.SignInAsync(CookieAuthenticationDefaults.AuthenticationScheme, new ClaimsPrincipal(identity));
            return Results.Ok(new { user = OwnerId });
        }).RequireRateLimiting("login");

        app.MapGet("/api/session", (HttpContext context) => Results.Ok(new { user = context.User.FindFirstValue(ClaimTypes.NameIdentifier) }))
            .RequireAuthorization();
        app.MapDelete("/api/session", async (HttpContext context) =>
        {
            await context.SignOutAsync(CookieAuthenticationDefaults.AuthenticationScheme);
            return Results.NoContent();
        }).RequireAuthorization();
    }
}
