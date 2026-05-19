import pygame
import asyncio
import random

# Constants
GRID_SIZE = 30
CELL_SIZE = 20
WIDTH = GRID_SIZE * CELL_SIZE
HEIGHT = GRID_SIZE * CELL_SIZE
FPS = 60  # Increased FPS for faster simulation
NUM_CARS = 30 # Increased number of cars

# Colors
BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
GRAY = (169, 169, 169)
RED = (255, 0, 0)
GREEN = (0, 255, 0)
BLUE = (0, 0, 255)

# Traffic light states
RED_LIGHT = 0
GREEN_LIGHT = 1

# Directions
UP = 0
DOWN = 1
LEFT = 2
RIGHT = 3

class TrafficLight:
    def __init__(self, x, y, state=RED_LIGHT):
        self.x = x
        self.y = y
        self.state = state
        self.timer = 0
        self.cycle_length = 5 * FPS  # 5 seconds per state (adjusted for new FPS)

    def update(self):
        self.timer += 1
        if self.timer >= self.cycle_length:
            self.state = 1 - self.state  # Toggle between 0 and 1
            self.timer = 0

    def draw(self, screen):
        color = RED if self.state == RED_LIGHT else GREEN
        pygame.draw.circle(screen, color, (self.x, self.y), CELL_SIZE // 3)

class Car:
    def __init__(self, x, y, direction):
        self.x = x
        self.y = y
        self.direction = direction
        self.speed = 4  # Increased car speed
        self.stopped = False
        self.color = BLUE

    def move(self):
        if self.stopped:
            return

        if self.direction == UP:
            self.y -= self.speed
        elif self.direction == DOWN:
            self.y += self.speed
        elif self.direction == LEFT:
            self.x -= self.speed
        elif self.direction == RIGHT:
            self.x += self.speed

        # Wrap around the screen
        self.x %= WIDTH
        self.y %= HEIGHT

    def stop(self):
      self.stopped = True

    def start(self):
      self.stopped = False

    def draw(self, screen):
        rect = pygame.Rect(self.x - CELL_SIZE // 4, self.y - CELL_SIZE // 4, CELL_SIZE // 2, CELL_SIZE // 2)
        pygame.draw.rect(screen, self.color, rect)

    def get_rect(self):
        return pygame.Rect(self.x - CELL_SIZE // 4, self.y - CELL_SIZE // 4, CELL_SIZE // 2, CELL_SIZE // 2)


def check_traffic_light(car, traffic_lights):
    for light in traffic_lights:
        light_x_cell = light.x // CELL_SIZE
        light_y_cell = light.y // CELL_SIZE
        car_x_cell = car.x // CELL_SIZE
        car_y_cell = car.y // CELL_SIZE

        if car_x_cell == light_x_cell and car_y_cell == light_y_cell:
            if car.direction in (UP, DOWN) and light.state == RED_LIGHT and (light_x_cell % 2 != 0):  # Vertical lights
                return True
            elif car.direction in (LEFT, RIGHT) and light.state == RED_LIGHT and (light_y_cell % 2 != 0):  # Horizontal
                return True
    return False

def check_collision(car, all_cars):
    car_rect = car.get_rect()
    for other_car in all_cars:
        if other_car != car:
          if car_rect.colliderect(other_car.get_rect()):
            return True
    return False

async def main():
    pygame.init()
    screen = pygame.display.set_mode((WIDTH, HEIGHT))
    pygame.display.set_caption("Autonomous Traffic Simulation")
    clock = pygame.time.Clock()

    # Create roads (simple grid)
    roads = []
    for x in range(0, GRID_SIZE, 2):
        for y in range(GRID_SIZE):
            roads.append((x * CELL_SIZE, y * CELL_SIZE))
    for y in range(0, GRID_SIZE, 2):
        for x in range(GRID_SIZE):
            roads.append((x * CELL_SIZE, y * CELL_SIZE))

    # Create traffic lights at intersections
    traffic_lights = []
    for x in range(1, GRID_SIZE, 2):
        for y in range(1, GRID_SIZE, 2):
            traffic_lights.append(TrafficLight(x * CELL_SIZE, y * CELL_SIZE))

    # Create initial cars
    cars = []
    for _ in range(NUM_CARS):  # Use the constant
      x = random.choice(roads)[0] + CELL_SIZE//2
      y = random.choice(roads)[1] + CELL_SIZE//2
      direction = random.choice([UP, DOWN, LEFT, RIGHT])
      cars.append(Car(x,y,direction))


    running = True
    while running:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False

        # Update traffic lights
        for light in traffic_lights:
            light.update()

        # Update and move cars
        for car in cars:
            # Basic AI: Stop at red lights, avoid collisions
            if check_traffic_light(car, traffic_lights):
              car.stop()
            elif check_collision(car, cars):
              car.stop()
            else:
              car.start()
              car.move()

        # Draw everything
        screen.fill(WHITE)

        # Draw roads
        for road in roads:
            pygame.draw.rect(screen, GRAY, (road[0], road[1], CELL_SIZE, CELL_SIZE))

        # Draw traffic lights
        for light in traffic_lights:
            light.draw(screen)

        # Draw cars
        for car in cars:
            car.draw(screen)

        pygame.display.flip()
        await asyncio.sleep(0)
        clock.tick(FPS)  # Use the constant

    pygame.quit()

if __name__ == "__main__":
    asyncio.run(main())