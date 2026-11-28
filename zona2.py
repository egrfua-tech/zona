import pygame
import random
import math

pygame.init()

# ---------- Настройки ----------
WIDTH, HEIGHT = 900, 600
screen = pygame.display.set_mode((WIDTH, HEIGHT))
pygame.display.set_caption("S.T.A.L.K.E.R. mini — Зона")
clock = pygame.time.Clock()
FPS = 60

# Цвета
GRASS = (34, 45, 30)
DARK = (20, 25, 18)
RED = (200, 40, 40)
GREEN = (80, 200, 80)
YELLOW = (230, 200, 60)
GRAY = (150, 150, 150)
BLUE = (60, 120, 220)

font = pygame.font.SysFont("consolas", 20)
big_font = pygame.font.SysFont("consolas", 40, bold=True)

# ---------- Игрок ----------
player = pygame.Rect(WIDTH // 2, HEIGHT // 2, 30, 30)
player_hp = 100
player_rad = 0
max_rad = 100

# Стрельба
bullets = []          # [x, y, dx, dy]
shoot_cooldown = 0

# ---------- Мутанты ----------
mutants = []
mutant_spawn_timer = 0

# ---------- Артефакты и аномалии ----------
artifacts = []
anomalies = []

def spawn_anomaly():
    anomalies.append({
        "x": random.randint(50, WIDTH - 50),
        "y": random.randint(50, HEIGHT - 50),
        "r": random.randint(25, 45),
        "pulse": random.randint(0, 100),
    })

def spawn_artifact():
    # артефакт спавнится рядом с аномалией
    a = random.choice(anomalies)
    artifacts.append({
        "x": a["x"] + random.randint(-40, 40),
        "y": a["y"] + random.randint(-40, 40),
    })

for _ in range(5):
    spawn_anomaly()
for _ in range(5):
    spawn_artifact()

score = 0
game_over = False

# ---------- Главный цикл ----------
running = True
while running:
    clock.tick(FPS)

    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            running = False
        if event.type == pygame.MOUSEBUTTONDOWN and not game_over:
            # стреляем в сторону курсора
            mx, my = pygame.mouse.get_pos()
            dx, dy = mx - player.centerx, my - player.centery
            dist = math.hypot(dx, dy) or 1
            bullets.append([player.centerx, player.centery, dx / dist * 8, dy / dist * 8])

    keys = pygame.key.get_pressed()

    if not game_over:
        # ---- Движение игрока ----
        speed = 4
        if keys[pygame.K_w]: player.y -= speed
        if keys[pygame.K_s]: player.y += speed
        if keys[pygame.K_a]: player.x -= speed
        if keys[pygame.K_d]: player.x += speed
        player.clamp_ip(screen.get_rect())

        # ---- Аномалии: радиация и урон ----
        in_anomaly = False
        for an in anomalies:
            dist = math.hypot(player.centerx - an["x"], player.centery - an["y"])
            if dist < an["r"]:
                in_anomaly = True
        if in_anomaly:
            player_rad += 0.3
            player_hp -= 0.1
        else:
            player_rad = max(0, player_rad - 0.05)
        if player_rad >= max_rad:
            player_hp -= 0.5

        # ---- Мутанты ----
        mutant_spawn_timer += 1
        if mutant_spawn_timer > 180:  # новый мутант каждые 3 секунды
            mutant_spawn_timer = 0
            side = random.choice(["top", "bottom", "left", "right"])
            if side == "top":
                x, y = random.randint(0, WIDTH), -30
            elif side == "bottom":
                x, y = random.randint(0, WIDTH), HEIGHT + 30
            elif side == "left":
                x, y = -30, random.randint(0, HEIGHT)
            else:
                x, y = WIDTH + 30, random.randint(0, HEIGHT)
            mutants.append({"x": x, "y": y, "hp": 3, "speed": random.uniform(0.8, 1.6)})

        for m in mutants:
            dx, dy = player.centerx - m["x"], player.centery - m["y"]
            dist = math.hypot(dx, dy) or 1
            m["x"] += dx / dist * m["speed"]
            m["y"] += dy / dist * m["speed"]
            # укус
            if dist < 30:
                player_hp -= 0.2
                m["x"] -= dx / dist * 5
                m["y"] -= dy / dist * 5

        # ---- Пули ----
        for b in bullets[:]:
            b[0] += b[2]
            b[1] += b[3]
            if b[0] < -20 or b[0] > WIDTH + 20 or b[1] < -20 or b[1] > HEIGHT + 20:
                bullets.remove(b)
                continue
            for m in mutants[:]:
                if math.hypot(b[0] - m["x"], b[1] - m["y"]) < 20:
                    m["hp"] -= 1
                    if b in bullets:
                        bullets.remove(b)
                    if m["hp"] <= 0:
                        mutants.remove(m)
                        score += 10
                    break

        # ---- Сбор артефактов ----
        for art in artifacts[:]:
            if math.hypot(player.centerx - art["x"], player.centery - art["y"]) < 25:
                artifacts.remove(art)
                score += 50
                player_rad = max(0, player_rad - 20)
                spawn_artifact()

        # ---- Смерть ----
        if player_hp <= 0:
            game_over = True

    # ---------- Рисование ----------
    screen.fill(GRASS)

    # трава-текстура (пятна)
    for i in range(40):
        x = (i * 137) % WIDTH
        y = (i * 89) % HEIGHT
        pygame.draw.circle(screen, DARK, (x, y), 8)

    # аномалии
    for an in anomalies:
        an["pulse"] = (an["pulse"] + 3) % 100
        r = an["r"] + math.sin(an["pulse"] / 10) * 5
        color = YELLOW if in_anomaly and an is None else (120, 120, 40)
        pygame.draw.circle(screen, (100, 100, 30), (int(an["x"]), int(an["y"])), int(r), 2)
        pygame.draw.circle(screen, (140, 140, 40), (int(an["x"]), int(an["y"])), int(r / 2), 1)

    # артефакты
    for art in artifacts:
        pygame.draw.circle(screen, BLUE, (int(art["x"]), int(art["y"])), 8)
        glow = pygame.Surface((24, 24), pygame.SRCALPHA)
        pygame.draw.circle(glow, (60, 120, 220, 80), (12, 12), 12)
        screen.blit(glow, (art["x"] - 12, art["y"] - 12))

    # пули
    for b in bullets:
        pygame.draw.circle(screen, YELLOW, (int(b[0]), int(b[1])), 3)

    # мутанты
    for m in mutants:
        pygame.draw.circle(screen, RED, (int(m["x"]), int(m["y"])), 15)
        pygame.draw.circle(screen, (120, 20, 20), (int(m["x"]), int(m["y"])), 8)

    # игрок
    pygame.draw.rect(screen, GREEN, player, border_radius=8)
    pygame.draw.circle(screen, (30, 80, 30), player.center, 8)

    # прицел
    mx, my = pygame.mouse.get_pos()
    pygame.draw.line(screen, GRAY, (mx - 10, my), (mx + 10, my), 1)
    pygame.draw.line(screen, GRAY, (mx, my - 10), (mx, my + 10), 1)

    # ---- Интерфейс ----
    pygame.draw.rect(screen, (40, 40, 40), (10, 10, 204, 14))
    pygame.draw.rect(screen, RED, (12, 12, int(player_hp * 2), 10))
    pygame.draw.rect(screen, (40, 40, 40), (10, 30, 204, 14))
    pygame.draw.rect(screen, (180, 180, 60), (12, 32, int(player_rad * 2), 10))
    screen.blit(font.render(f"HP", True, RED), (220, 8))
    screen.blit(font.render(f"RAD", True, YELLOW), (220, 28))
    screen.blit(font.render(f"Счёт: {score}", True, (255, 255, 255)), (WIDTH - 150, 10))

    if game_over:
        text = big_font.render("ВЫ ПОГИБЛИ В ЗОНЕ", True, RED)
        screen.blit(text, (WIDTH // 2 - text.get_width() // 2, HEIGHT // 2 - 40))
        hint = font.render("Нажмите R, чтобы начать заново", True, (255, 255, 255))
        screen.blit(hint, (WIDTH // 2 - hint.get_width() // 2, HEIGHT // 2 + 20))
        if keys[pygame.K_r]:
            # рестарт
            player_hp = 100
            player_rad = 0
            score = 0
            game_over = False
            mutants.clear()
            bullets.clear()
            player.center = (WIDTH // 2, HEIGHT // 2)

    pygame.display.flip()

pygame.quit()
