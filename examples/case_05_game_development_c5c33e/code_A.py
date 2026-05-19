import asyncio
import pygame
import random

# Initialize PyGame
pygame.init()

# Constants
SCREEN_WIDTH, SCREEN_HEIGHT = 800, 600
ROAD_WIDTH = 100
CAR_LENGTH = 40
CAR_WIDTH = 20
FPS = 60  # Increased FPS for faster simulation
SPEED_INCREMENT = 1  # Increased speed for cars
RED, GREEN, YELLOW = (255, 0, 0), (0, 255, 0), (255, 255, 0)

# Directions
UP, DOWN, LEFT, RIGHT = 0, 1, 2, 3

class TrafficLight:
    def __init__(self, x, y):
        self.x, self.y = x, y
        self.state = RED
        self.timer = 0

    def update(self):
        self.timer += 1
        if self.state == RED and self.timer > 120:
            self.state = GREEN
            self.timer = 0
        elif self.state == GREEN and self.timer > 120:
            self.state = YELLOW
            self.timer = 0
        elif self.state == YELLOW and self.timer > 30:
            self.state = RED
            self.timer = 0

    def draw(self, screen):
        pygame.draw.circle(screen, self.state, (self.x, self.y), 15)

class Car:
    def __init__(self, x, y, direction):
        self.x, self.y = x, y
        self.direction = direction
        self.speed = 2 + SPEED_INCREMENT  # Increased speed
        self.waiting = False

    def move(self, traffic_lights, cars):
        if self.waiting:
            return

        new_x, new_y = self.x, self.y
        if self.direction == UP:
            new_y -= self.speed
        elif self.direction == DOWN:
            new_y += self.speed
        elif self.direction == LEFT:
            new_x -= self.speed
        elif self.direction == RIGHT:
            new_x += self.speed

        # Check for collisions
        for car in cars:
            if car != self and abs(car.x - new_x) < CAR_WIDTH and abs(car.y - new_y) < CAR_LENGTH:
                self.waiting = True
                return

        # Check for traffic lights
        for tl in traffic_lights:
            if self.direction == UP and self.y - CAR_LENGTH // 2 <= tl.y + 15 and abs(self.x - tl.x) < 15:
                if tl.state == RED:
                    self.waiting = True
                    return
            elif self.direction == DOWN and self.y + CAR_LENGTH // 2 >= tl.y - 15 and abs(self.x - tl.x) < 15:
                if tl.state == RED:
                    self.waiting = True
                    return
            elif self.direction == LEFT and self.x - CAR_WIDTH // 2 <= tl.x + 15 and abs(self.y - tl.y) < 15:
                if tl.state == RED:
                    self.waiting = True
                    return
            elif self.direction == RIGHT and self.x + CAR_WIDTH // 2 >= tl.x - 15 and abs(self.y - tl.y) < 15:
                if tl.state == RED:
                    self.waiting = True
                    return

        self.x, self.y = new_x, new_y
        self.waiting = False

    def draw(self, screen):
        rect = pygame.Rect(self.x - CAR_WIDTH // 2, self.y - CAR_LENGTH // 2, CAR_WIDTH, CAR_LENGTH)
        pygame.draw.rect(screen, (0, 0, 255), rect)

class Road:
    def __init__(self, x, y, direction):
        self.x, self.y = x, y
        self.direction = direction

    def draw(self, screen):
        if self.direction == UP or self.direction == DOWN:
            pygame.draw.rect(screen, (192, 192, 192), (self.x - ROAD_WIDTH // 2, self.y - SCREEN_HEIGHT // 2, ROAD_WIDTH, SCREEN_HEIGHT))
        else:
            pygame.draw.rect(screen, (192, 192, 192), (self.x - SCREEN_WIDTH // 2, self.y - ROAD_WIDTH // 2, SCREEN_WIDTH, ROAD_WIDTH))

def create_traffic_lights():
    return [
        TrafficLight(SCREEN_WIDTH // 4, SCREEN_HEIGHT // 4),
        TrafficLight(3 * SCREEN_WIDTH // 4, SCREEN_HEIGHT // 4),
        TrafficLight(SCREEN_WIDTH // 4, 3 * SCREEN_HEIGHT // 4),
        TrafficLight(3 * SCREEN_WIDTH // 4, 3 * SCREEN_HEIGHT // 4)
    ]

def create_cars():
    return [
        Car(random.randint(ROAD_WIDTH // 2, SCREEN_WIDTH - ROAD_WIDTH // 2), -CAR_LENGTH, DOWN) for _ in range(10)
    ] + [
        Car(random.randint(ROAD_WIDTH // 2, SCREEN_WIDTH - ROAD_WIDTH // 2), SCREEN_HEIGHT + CAR_LENGTH, UP) for _ in range(10)
    ] + [
        Car(-CAR_WIDTH, random.randint(ROAD_WIDTH // 2, SCREEN_HEIGHT - ROAD_WIDTH // 2), RIGHT) for _ in range(10)
    ] + [
        Car(SCREEN_WIDTH + CAR_WIDTH, random.randint(ROAD_WIDTH // 2, SCREEN_HEIGHT - ROAD_WIDTH // 2), LEFT) for _ in range(10)
    ]

def create_roads():
    return [
        Road(SCREEN_WIDTH // 2, SCREEN_HEIGHT // 4, UP),
        Road(SCREEN_WIDTH // 2, 3 * SCREEN_HEIGHT // 4, DOWN),
        Road(SCREEN_WIDTH // 4, SCREEN_HEIGHT // 2, LEFT),
        Road(3 * SCREEN_WIDTH // 4, SCREEN_HEIGHT // 2, RIGHT)
    ]

async def main():
    screen = pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT))
    clock = pygame.time.Clock()
    traffic_lights = create_traffic_lights()
    cars = create_cars()
    roads = create_roads()

    while True:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                pygame.quit()
                return

        screen.fill((255, 255, 255))
        for road in roads:
            road.draw(screen)
        for tl in traffic_lights:
            tl.update()
            tl.draw(screen)
        for car in cars:
            car.move(traffic_lights, cars)
            car.draw(screen)

        pygame.display.flip()
        clock.tick(FPS)
        await asyncio.sleep(0)

if __name__ == "__main__":
    asyncio.run(main())