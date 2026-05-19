import pygame
import time
import asyncio

class KeyboardTracker:
    def __init__(self):
        pygame.init()
        
        # Screen setup
        self.WIDTH, self.HEIGHT = 900, 500
        self.screen = pygame.display.set_mode((self.WIDTH, self.HEIGHT))
        pygame.display.set_caption("Advanced Keyboard Tracker")
        
        # Colors
        self.WHITE = (255, 255, 255)
        self.BLACK = (0, 0, 0)
        self.GRAY = (200, 200, 200)
        self.GREEN = (0, 255, 0)
        self.LIGHT_BLUE = (173, 216, 230)
        
        # Typing tracking
        self.typed_text = ""
        self.start_time = None
        self.total_words = 0
        self.wpm = 0
        
        # Keyboard layout with more precise key configurations
        self.keyboard_layout = [
            {'row': '1234567890-=', 'y_offset': 0},
            {'row': 'QWERTYUIOP[]', 'y_offset': 1},
            {'row': 'ASDFGHJKL;\'', 'y_offset': 1.5},
            {'row': 'ZXCVBNM,./', 'y_offset': 2.5}
        ]
        
        # Fonts
        self.font = pygame.font.Font(None, 36)
        self.small_font = pygame.font.Font(None, 24)
        
        # Active keys
        self.active_keys = set()

    def draw_keyboard(self):
        # Clear keyboard area
        pygame.draw.rect(self.screen, self.WHITE, (50, 300, 800, 150))
        
        # Keyboard drawing parameters
        key_width, key_height = 50, 50
        start_x, start_y = 50, 300
        
        # Draw main keyboard rows
        for layout_row in self.keyboard_layout:
            row = layout_row['row']
            y_offset = layout_row['y_offset']
            
            for key_index, key in enumerate(row):
                x = start_x + key_index * (key_width + 5)
                y = start_y + y_offset * (key_height + 5)
                
                # Check if key is active
                key_color = self.GREEN if key.upper() in self.active_keys else self.GRAY
                
                # Draw key rectangle
                pygame.draw.rect(self.screen, key_color, (x, y, key_width, key_height))
                
                # Render key text
                key_surface = self.small_font.render(key, True, self.BLACK)
                key_rect = key_surface.get_rect(center=(x + key_width/2, y + key_height/2))
                self.screen.blit(key_surface, key_rect)
        
        # Draw Space Bar
        space_width = 400
        space_x = start_x + 150
        space_y = start_y + 3.5 * (key_height + 5)
        space_color = self.LIGHT_BLUE if 'SPACE' in self.active_keys else self.GRAY
        
        pygame.draw.rect(self.screen, space_color, (space_x, space_y, space_width, key_height))
        space_surface = self.small_font.render('SPACE', True, self.BLACK)
        space_rect = space_surface.get_rect(center=(space_x + space_width/2, space_y + key_height/2))
        self.screen.blit(space_surface, space_rect)

    def calculate_wpm(self):
        if not self.start_time:
            return 0
        
        elapsed_time = (time.time() - self.start_time) / 60  # minutes
        words = len(self.typed_text.split())
        return int(words / max(elapsed_time, 0.1))

    def render_text(self):
        # Clear text area
        pygame.draw.rect(self.screen, self.WHITE, (50, 100, 800, 150))
        
        # Render typed text with word wrapping
        words = self.typed_text.split()
        lines = []
        current_line = []
        
        for word in words:
            test_line = ' '.join(current_line + [word])
            test_surface = self.font.render(test_line, True, self.BLACK)
            
            if test_surface.get_width() < 700:
                current_line.append(word)
            else:
                lines.append(' '.join(current_line))
                current_line = [word]
        
        if current_line:
            lines.append(' '.join(current_line))
        
        # Render lines
        for i, line in enumerate(lines[-3:]):  # Show last 3 lines
            text_surface = self.font.render(line, True, self.BLACK)
            self.screen.blit(text_surface, (50, 100 + i * 40))
        
        # Render WPM
        wpm = self.calculate_wpm()
        wpm_surface = self.small_font.render(f"Typing Speed: {wpm} WPM", True, self.BLACK)
        self.screen.blit(wpm_surface, (50, 50))

async def main():
    tracker = KeyboardTracker()
    clock = pygame.time.Clock()
    running = True

    while running:
        # Fill screen
        tracker.screen.fill(tracker.WHITE)
        
        # Event handling
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            
            # Key down events
            if event.type == pygame.KEYDOWN:
                # Start timer on first key press
                if not tracker.start_time:
                    tracker.start_time = time.time()
                
                # Handle key presses
                if event.key == pygame.K_BACKSPACE:
                    tracker.typed_text = tracker.typed_text[:-1]
                elif event.key == pygame.K_SPACE:
                    tracker.typed_text += " "
                    tracker.active_keys.add('SPACE')
                elif event.unicode.isprintable():
                    tracker.typed_text += event.unicode
                
                # Track active keys
                tracker.active_keys.add(pygame.key.name(event.key).upper())
            
            # Key up events
            if event.type == pygame.KEYUP:
                # Remove from active keys
                try:
                    tracker.active_keys.remove(pygame.key.name(event.key).upper())
                except KeyError:
                    pass
                
                # Remove SPACE
                if event.key == pygame.K_SPACE:
                    tracker.active_keys.discard('SPACE')

        # Draw components
        tracker.draw_keyboard()
        tracker.render_text()
        
        # Update display
        pygame.display.flip()
        
        # Control frame rate
        clock.tick(60)
        
        # Allow other async tasks to run
        await asyncio.sleep(0)

    pygame.quit()

if __name__ == "__main__":
    asyncio.run(main())